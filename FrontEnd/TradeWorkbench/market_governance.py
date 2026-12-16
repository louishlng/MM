"""Versioned market snapshots, quote quality/IPV, and full-revaluation mark attribution."""
from __future__ import annotations
import copy, json, math, xml.etree.ElementTree as ET
from datetime import date
from pathlib import Path
from flask import Blueprint, jsonify, request, render_template
from control_core import *
from governance_core import *
from risk_control import effective_market, provenance, get_values, portfolio_xml, reporting, text_field, mode_for
from product_samples import DATE, market_date, snapshot, run_portfolio, fields as xml_fields, load_trade, safe_json
from portfolio_analytics import normalize_edits
from blotter import valuation_values

bp=Blueprint("governance",__name__)

def market_records(conn):
    manual=[json.loads(row[0]) for row in conn.execute("SELECT record FROM market_captures ORDER BY created DESC LIMIT 300")]
    linked=[{"id":c["id"],"marketId":c["marketId"],"name":c["name"]+" (valuation)","created":c["created"],"asOf":c["valuationDate"],"engine":c["engine"]} for c in capture_list(conn)]
    return sorted(manual+linked,key=lambda x:x["created"],reverse=True)

def current_edits_from_market(m):
    if not m["source"].startswith("ORE"):raise ValueError("Native ORE replay requires a Products sample market.")
    src=snapshot(market_date(m["asOf"]))
    if digest(src)!=m.get("sourceDigest"):raise ValueError("Original ORE sample market source changed. Restore matching source version before replay.")
    if len(src)!=len(m["rows"]) or any(x[:2]!=y[:2] for x,y in zip(src,m["rows"])):raise ValueError("Market identifier grid differs; replay unavailable.")
    return normalize_edits({str(i):r[2] for i,r in enumerate(m["rows"]) if numeric(r[2])!=numeric(src[i][2])})

def replay_guard(c):
    if provenance(c["engine"])["hash"]!=c["provenance"]["hash"]:raise ValueError("Pricing configuration, engine or binding changed since capture. Restore matching configuration to replay.")

def fcn_inputs(trades,changes):
    """Snapshot-only override fields; no amendment to book or contractual reference prices."""
    if not isinstance(changes,dict):raise ValueError("FCN inputs must be an object indexed by trade ID.")
    ids={t["tradeId"] for t in trades}
    if not set(changes)<=ids:raise ValueError("FCN market inputs refer to a trade outside the selected scope.")
    result=copy.deepcopy(trades)
    for t in result:
        if t["tradeId"] not in changes:continue
        if t["tradeType"]!="CustomAutocallableFCN":raise ValueError("FCN market inputs are only permitted for custom FCNs.")
        payload=changes[t["tradeId"]]
        if not isinstance(payload,dict) or set(payload)-{"MarketAndModel","Underlyings"}:raise ValueError("Use MarketAndModel and Underlyings objects; economics cannot be overridden.")
        _,trade=load_trade(t["sampleId"])
        allowed=xml_fields(trade)
        groups={}
        for f in allowed:
            groups.setdefault(f["group"],{})[f["label"]]=f
        model=payload.get("MarketAndModel",{})
        if not isinstance(model,dict):raise ValueError("MarketAndModel must be an object.")
        for k,v in model.items():
            if k not in groups["MarketAndModel"]:raise ValueError("Unknown FCN market field: "+k)
            t["fields"][groups["MarketAndModel"][k]["key"]]=json.dumps(v,separators=(",",":")) if isinstance(v,(dict,list)) else str(v)
        stocks=payload.get("Underlyings",{})
        if not isinstance(stocks,dict):raise ValueError("Underlyings must be indexed by ticker.")
        stock_groups={}
        for group,g in groups.items():
            if group.startswith("Underlyings"):
                ticker=g["Ticker"]["value"]
                ticker=t["fields"].get(g["Ticker"]["key"],ticker)
                stock_groups[ticker]=g
        for ticker,values in stocks.items():
            if ticker not in stock_groups or not isinstance(values,dict):raise ValueError("Unknown FCN ticker or invalid quote object.")
            for k,v in values.items():
                if k not in ("Spot","VolatilityPercent","DividendYieldPercent"):raise ValueError("Only FCN spot, vol and dividend may be overridden.")
                t["fields"][stock_groups[ticker][k]["key"]]=str(v)
    return result

def full_attribution(a,b,ma,mb,runner):
    """Sequential, order-dependent exact repricing of unchanged economics; explicit replay residual."""
    bridge=compare_marks(a,b);replay_guard(a);replay_guard(b)
    if a["provenance"]["hash"]!=b["provenance"]["hash"]:raise ValueError("Snapshots have different model/configuration fingerprints.")
    ids={x["tradeId"] for x in bridge["rows"] if x["category"]=="EXISTING"}
    if not ids:return {"rows":[],"steps":[],"note":"No unchanged trades for market attribution."}
    trades=[x for x in a["trades"] if x["tradeId"] in ids]
    pa=portfolio_xml(a,ids);pb=portfolio_xml(b,ids);ccy=a["currency"]
    marks_a={i:finite(a["values"].get(i,{}).get("npvBase")) for i in ids};marks_b={i:finite(b["values"].get(i,{}).get("npvBase")) for i in ids}
    def price(p,e,label):
        _,v=get_values(p,trades,ccy,e,runner,label,a["valuationDate"] if a["engine"]=="ORE" else DATE)
        x={i:finite(v.get(i,{}).get("npvBase")) for i in ids}
        if any(w is None for w in x.values()):raise ValueError("Repricing returned incomplete coverage for "+label)
        return x
    def delta(new,old):return {i:new[i]-old[i] for i in ids}
    steps=[];results={i:{"tradeId":i} for i in sorted(ids)}
    def record(label,values):
        steps.append({"factor":label,"value":strict(list(values.values()))})
        for i,v in values.items():results[i][label]=v
    if a["engine"]=="ORE":
        if a["valuationDate"]!=b["valuationDate"]:raise ValueError("Native ORE sample supports same-as-of market attribution only.")
        ea=current_edits_from_market(ma);eb=current_edits_from_market(mb)
        current=dict(ea);previous=price(pa,current,"PNL_OPEN_REPLAY")
        record("Opening replay difference",{i:previous[i]-marks_a[i] if marks_a[i] is not None else None for i in ids})
        groups={}
        src=snapshot(a["valuationDate"])
        for k in set(ea)|set(eb):
            idx=int(k)
            if numeric(ea.get(k,src[idx][2]))!=numeric(eb.get(k,src[idx][2])):groups.setdefault(quote_group(src[idx][1]),[]).append(k)
        for group in ("Rates","FX","Equity","Volatility","Credit","Commodity","Bond","Inflation","Correlation","Other"):
            if group not in groups:continue
            for k in groups[group]:
                if k in eb:current[k]=eb[k]
                else:current.pop(k,None)
            n=price(pa,current,"PNL_"+group);record(group,delta(n,previous));previous=n
        final=price(pb,eb,"PNL_CLOSE_REPLAY")
        record("Closing definition replay",delta(final,previous));previous=final
    else:
        current=copy.deepcopy(pa);previous=price(current,{},"PNL_OPEN_REPLAY")
        record("Opening replay difference",{i:previous[i]-marks_a[i] if marks_a[i] is not None else None for i in ids})
        destination={t.get("id"):t for t in pb}
        # Roll the clock and historical observations together, then replace explicit model fields.
        for name,tags,stock_tags in (
            ("Time / fixings",["ValuationDate","HistoricalCloses","DisruptedDays"],[]),
            ("Equity",[],["Spot"]),("Volatility",[],["VolatilityPercent"]),("Dividends",[],["DividendYieldPercent"]),
            ("Rates",["HKDInterestRatePercent"],[]),("Issuer spread",["IssuerDiscountSpreadBP"],[]),
            ("FX",["HKDPerUSD"],[]),("Correlation",["Correlation12","Correlation13","Correlation23"],[]),
            ("Expenses / simulation settings",["CashSettlementExpensePerNote","PhysicalSettlementExpensePerNote","Paths","Seed"],[])):
            changed=False
            for t in current:
                other=destination[t.get("id")]
                for tag in tags:
                    x=t.find("./MarketAndModel/"+tag);y=other.find("./MarketAndModel/"+tag)
                    if x is not None and y is not None and x.text!=y.text:x.text=y.text;changed=True
                for x,y in zip(t.findall("./Underlyings/Stock"),other.findall("./Underlyings/Stock")):
                    for tag in stock_tags:
                        n=x.find(tag);m=y.find(tag)
                        if n.text!=m.text:n.text=m.text;changed=True
            if changed:
                n=price(current,{},"PNL_"+name);record(name,delta(n,previous));previous=n
        final=price(pb,{},"PNL_CLOSE_REPLAY");record("Closing definition replay",delta(final,previous));previous=final
    record("Closing replay difference",{i:marks_b[i]-previous[i] if marks_b[i] is not None else None for i in ids})
    total=strict([x["value"] for x in steps])
    observed=strict([marks_b[i]-marks_a[i] if marks_a[i] is not None and marks_b[i] is not None else None for i in ids])
    return {"rows":list(results.values()),"steps":steps,"explained":total,"observed":observed,"residual":observed-total if observed is not None and total is not None else None,
            "note":"Sequential full repricing of unchanged economics; allocation is order-dependent. New/removed/amended marks are separate inventory effects. Replay differences are shown, not forced into market factors."}

def register_governance_routes(app,runner,run_lock):
    app.config["MM_GOVERNANCE"]=True
    def db():return storage(app.config["CONTROL_DB"])
    def handle(f):
        from functools import wraps
        @wraps(f)
        def wrapped(*a,**kw):
            try:return f(*a,**kw)
            except (ValueError,TypeError,KeyError,OverflowError) as e:return jsonify(error=str(e)),400
            except ImportError:return jsonify(error="ORE Python bindings unavailable."),503
            except Exception as e:app.logger.exception("Market governance failure");return jsonify(error=str(e)),500
        return wrapped
    def record(conn,kind,data):
        x={"id":uid(),"created":stamp(),"kind":kind,**data}
        conn.execute("INSERT INTO pnl_runs VALUES (?,?,?)",(x["id"],x["created"],packed(x)));append_audit(conn,kind,{"id":x["id"]});return x
    @bp.get("/market-governance")
    def market_page():return render_template("market_governance.html",active_page="governance")
    @bp.get("/pnl")
    def pnl_page():return render_template("pnl.html",active_page="pnl")
    @bp.get("/api/governance")
    @handle
    def overview():
        with db() as c:
            runs=[unpack(r[0]) for r in c.execute("SELECT record FROM pnl_runs ORDER BY created DESC LIMIT 100")]
            summaries=[{k:r.get(k) for k in ("id","kind","created","marketId","openingId","closingId","captureId","valuationDate","currency")} for r in runs]
            return jsonify(markets=market_records(c),captures=capture_list(c),runs=summaries,overrides=[json.loads(r[0]) for r in c.execute("SELECT record FROM overrides ORDER BY created DESC LIMIT 500")])
    @bp.post("/api/governance/market")
    @handle
    def save_market():
        p=request.get_json(silent=True) or {};name=text_field(p.get("name") or "Historical market snapshot","snapshot label")
        market=effective_market(normalize_edits(p.get("marketEdits",{})),market_date(p.get("asOf",DATE)))
        with db() as c:
            k=market_store(c,market);r={"id":uid(),"marketId":k,"name":name,"created":stamp(),"asOf":market["asOf"],"engine":"ORE"}
            c.execute("INSERT INTO market_captures VALUES (?,?,?)",(r["id"],r["created"],encode(r)));append_audit(c,"MARKET_SNAPSHOT_CREATED",r)
            return jsonify(r),201
    @bp.get("/api/governance/market/<mid>")
    @handle
    def market_detail(mid):
        with db() as c:m=market_read(c,mid)
        expected=request.args.get("expected") or m.get("asOf")
        quality_result=quality(m,expected);q=request.args.get("q","").lower();family=request.args.get("family","");issues=request.args.get("issues")=="1"
        issue_map={r["index"]:r["issues"] for r in quality_result["issues"]}
        rows=[{"index":i,"date":d,"quote":k,"value":v,"issues":issue_map.get(i,[])} for i,(d,k,v) in enumerate(m["rows"]) if (not q or q in k.lower()) and (not family or k.split("/")[0]==family) and (not issues or i in issue_map)]
        page=max(0,int(request.args.get("page",0)));start=page*100
        return jsonify({"marketId":mid,"source":m["source"],"quality":{k:v for k,v in quality_result.items() if k!="issues"},"rows":rows[start:start+100],"total":len(rows),"page":page})
    @bp.get("/api/governance/market/<mid>/export")
    @handle
    def market_export(mid):
        with db() as c:return jsonify(market_read(c,mid))
    @bp.post("/api/governance/market-compare")
    @handle
    def compare_market():
        p=request.get_json(silent=True) or {}
        with db() as c:a=market_read(c,p["openingId"]);b=market_read(c,p["closingId"])
        if a["source"]!=b["source"]:raise ValueError("Compare markets from the same source.")
        if not a["source"].startswith("ORE"):raise ValueError("FCN user inputs are stored with valuation snapshots; compare them using P&L replay.")
        rows=quote_comparison(a,b);q=str(p.get("search","")).lower();rows=[r for r in rows if (not q or q in r["identifier"].lower()) and (not p.get("changedOnly",True) or r["status"]!="UNCHANGED")];page=max(0,int(p.get("page",0)))
        return jsonify(rows=rows if p.get("exportAll") is True else rows[page*100:page*100+100],total=len(rows),page=page,openingDate=a["asOf"],closingDate=b["asOf"],note="Captured source quotes; same-date comparisons are overrides/scenario differences, not historical returns.")
    @bp.post("/api/governance/ipv")
    @handle
    def run_ipv():
        p=request.get_json(silent=True) or {}
        with db() as c:
            m=market_read(c,p["marketId"])
            if not m["source"].startswith("ORE"):raise ValueError("IPV requires native source quote identifiers.")
            rows=ipv(m,p.get("csv"),float(p.get("tolerance",0)))
            return jsonify(record(c,"IPV",{"marketId":p["marketId"],"valuationDate":m["asOf"],"rows":rows,"source":text_field(p.get("source"),"independent source"),"coverage":dict(Counter(r["status"] for r in rows))})),201
    @bp.post("/api/governance/override")
    @handle
    def propose():
        p=request.get_json(silent=True) or {}
        with db() as c:
            m=market_read(c,p["marketId"]);current_edits_from_market(m)
            i=int(p["index"])
            if not 0<=i<len(m["rows"]):raise ValueError("Quote index outside selected source.")
            d,q,old=m["rows"][i];v=numeric(p.get("value"))
            if v is None:raise ValueError("Enter a finite source-unit quote.")
            r={"id":uid(),"created":stamp(),"marketId":p["marketId"],"sourceDigest":m["sourceDigest"],"index":i,"date":d,"quote":q,"old":old,"value":format(v,".17g"),"proposer":text_field(p.get("actor"),"proposer",80),"reason":text_field(p.get("reason"),"reason",1000),"state":"PENDING"}
            c.execute("INSERT INTO overrides VALUES (?,?,?)",(r["id"],r["created"],encode(r)));append_audit(c,"OVERRIDE_PROPOSED",r)
            return jsonify(r),201
    @bp.post("/api/governance/override/<oid>/decision")
    @handle
    def decide(oid):
        p=request.get_json(silent=True) or {};actor=text_field(p.get("actor"),"reviewer",80);reason=text_field(p.get("reason"),"review reason",1000);decision=p.get("decision")
        if decision not in ("APPROVED","REJECTED"):raise ValueError("Choose approve or reject.")
        with db() as c:
            c.execute("BEGIN IMMEDIATE")
            row=c.execute("SELECT record FROM overrides WHERE id=?",(oid,)).fetchone()
            if not row:raise ValueError("Proposal not found.")
            r=json.loads(row[0])
            if r["state"]!="PENDING":raise ValueError("Proposal already decided.")
            if actor.casefold()==r["proposer"].casefold():raise ValueError("Reviewer label must differ from proposer.")
            r.update(state=decision,reviewer=actor,reviewReason=reason,reviewedAt=stamp());c.execute("UPDATE overrides SET record=? WHERE id=?",(encode(r),oid));append_audit(c,"OVERRIDE_"+decision,r);return jsonify(r)
    @bp.post("/api/governance/override/<oid>/apply")
    @handle
    def apply(oid):
        with db() as c:
            row=c.execute("SELECT record FROM overrides WHERE id=?",(oid,)).fetchone()
            if not row:raise ValueError("Proposal not found.")
            r=json.loads(row[0])
            if r["state"]!="APPROVED" or r["sourceDigest"]!=digest(snapshot(market_date(r["date"]))):raise ValueError("Approved proposal and matching source required.")
            d,q,_=snapshot(market_date(r["date"]))[r["index"]]
            if (d,q)!=(r["date"],r["quote"]):raise ValueError("Source identifier changed.")
            append_audit(c,"OVERRIDE_APPLIED_TO_BROWSER",{"id":oid,"index":r["index"]})
            return jsonify(index=r["index"],value=r["value"],quote=r["quote"],asOf=r["date"])
    @bp.post("/api/governance/pnl")
    @handle
    def pnl():
        p=request.get_json(silent=True) or {}
        with db() as c:a=capture_read(c,p["openingId"]);b=capture_read(c,p["closingId"]);ma=market_read(c,a["marketId"]);mb=market_read(c,b["marketId"])
        bridge=adjusted_pnl(compare_marks(a,b),p.get("ledger",""),p.get("confirmed",False) is True)
        if p.get("fullRevaluation"):
            try:
                with run_lock:bridge["attribution"]=full_attribution(a,b,ma,mb,runner)
            except (ValueError,RuntimeError,ImportError) as exc:bridge["attributionError"]=str(exc)
        with db() as c:return jsonify(record(c,"PNL",bridge)),201
    @bp.get("/api/governance/pnl-periods/<cid>")
    @handle
    def periods(cid):
        from datetime import timedelta
        with db() as c:
            closing=capture_read(c,cid);asof=date.fromisoformat(closing["valuationDate"])
            summaries=[v for v in capture_list(c) if v["id"]!=cid and v["scope"]==closing["scope"] and v["currency"]==closing["currency"] and v["engine"]==closing["engine"] and v["created"]<closing["created"] and v["valuationDate"]<closing["valuationDate"]]
            out=[]
            for label,anchor in (("Prior available date",asof),("MTD",asof.replace(day=1)),("YTD",asof.replace(month=1,day=1))):
                candidates=sorted((x for x in summaries if x["valuationDate"]<anchor.isoformat()),key=lambda x:(x["valuationDate"],x["created"]),reverse=True)
                if not candidates:out.append({"period":label,"change":None,"reason":"No earlier dated snapshot"});continue
                a=capture_read(c,candidates[0]["id"]);r=compare_marks(a,closing);gap=(anchor-date.fromisoformat(a["valuationDate"])).days
                if gap>7:out.append({"period":label,"change":None,"openingDate":a["valuationDate"],"reason":"No recent snapshot at period boundary"});continue
                out.append({"period":label,"change":r["markChange"],"openingDate":a["valuationDate"],"closingDate":closing["valuationDate"],"reason":"Mark change, not ledger P&L"})
            return jsonify(out)
    @bp.post("/api/governance/reconcile")
    @handle
    def run_reconcile():
        p=request.get_json(silent=True) or {}
        with db() as c:
            a=capture_read(c,p["captureId"]);rows=reconcile(a,p.get("csv"),float(p.get("tolerance",0)))
            return jsonify(record(c,"RECONCILIATION",{"captureId":a["id"],"valuationDate":a["valuationDate"],"currency":a["currency"],"rows":rows,"source":text_field(p.get("source"),"mark source"),"coverage":dict(Counter(r["status"] for r in rows))})),201
    @bp.post("/api/governance/calibration")
    @handle
    def calibration():
        p=request.get_json(silent=True) or {}
        with db() as c:a=capture_read(c,p["captureId"]);m=market_read(c,a["marketId"])
        if a["engine"]!="ORE":raise ValueError("Native curve/surface calibration reports are only available for ORE portfolios.")
        replay_guard(a);edits=current_edits_from_market(m)
        with run_lock:r=run_portfolio(portfolio_xml(a),a["currency"],edits,runner,"CALIBRATION_REPLAY",npv_only=False,as_of=a["valuationDate"])
        reports={k:safe_json(v) for k,v in r["reports"].items() if "calibration" in k.lower() or k.lower().removesuffix(".csv") in ("market_objects","curves","curveconfig","marketdata")}
        with db() as c:
            saved=record(c,"CALIBRATION",{"captureId":a["id"],"valuationDate":r["valuationDate"],"currency":a["currency"],"runId":r["runId"],"reportCounts":{k:len(v) for k,v in reports.items()},"reports":reports,"note":"Native calibration/market reports; reported values only. Report presence is not a calibrated-model approval."})
            return jsonify({k:v for k,v in saved.items() if k!="reports"}),201
    @bp.get("/api/governance/run/<rid>")
    @handle
    def get_run(rid):
        with db() as c:
            r=c.execute("SELECT record FROM pnl_runs WHERE id=?",(rid,)).fetchone()
            if not r:raise ValueError("Report run not found.")
            data=unpack(r[0])
            if data["kind"]=="CALIBRATION":
                report=request.args.get("report")
                if report is not None:
                    rows=data["reports"].get(report)
                    if rows is None:raise ValueError("Native report not found.")
                    return jsonify(rows=rows if request.args.get("all")=="1" else rows[:300],count=len(rows))
                data.pop("reports",None)
            return jsonify(data)
    app.register_blueprint(bp)
