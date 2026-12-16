"""MM 1.5 Risk Control Center. Local, explicit snapshots; no booking from previews."""
from __future__ import annotations
import copy, hashlib, importlib.metadata, json, math, re, xml.etree.ElementTree as ET
from pathlib import Path
from statistics import NormalDist
from flask import Blueprint, jsonify, request, render_template
from blotter import database, get_book, revision, build_portfolio, validate_booking, portfolio_name, valuation_values
from product_samples import DATE, INPUT, market_date, market_source, snapshot, run_portfolio, safe_json
from portfolio_analytics import normalize_edits, signature, apply_shocks
from custom_fcn import TYPE as FCN_TYPE, price_trade
from control_core import *

bp=Blueprint("control",__name__)
STRESS=[{"kind":"equity","size":-10},{"kind":"rates","size":50},{"kind":"credit","size":50},{"kind":"fx","size":5},{"kind":"logvol","size":5},{"kind":"normalvol","size":10}]
FACTOR_SIGMA={"delta":1.5,"dv01":5,"cs01":5,"fxa":.7,"vega":.5,"normalVega":1}

def text_field(value,name,max_len=120):
    if not isinstance(value,str) or not value.strip() or len(value.strip())>max_len: raise ValueError("Enter "+name+".")
    return value.strip()

def reporting(value):
    value=str(value).upper()
    if not re.fullmatch("[A-Z]{3}",value):raise ValueError("Select a reporting currency.")
    return value

def load_book(app,scope):
    with database(app.config["BLOTTER_DB"]) as conn:
        b=get_book(conn)
        saved={k:json.loads(r[0]) for k in ("risk_overview","risk_scenario","advanced_book_exposure","advanced_book_schedule") if (r:=conn.execute("SELECT value FROM metadata WHERE key=?",(k,)).fetchone())}
    return b,[t for t in b["trades"] if not scope or t["portfolio"]==scope],saved

def mode_for(trades):
    custom=[t for t in trades if t["tradeType"]==FCN_TYPE]
    if custom and len(custom)!=len(trades):raise ValueError("Select a coherent portfolio: custom FCN and ORE sample dates/market inputs cannot be combined.")
    return "FCN" if custom else "ORE"

def provenance(engine):
    files=[Path(__file__).with_name(x) for x in ("custom_fcn.py","product_samples.py")] if engine=="FCN" else [p for p in INPUT.iterdir() if p.is_file() and p.name not in ("marketdata.csv","portfolio.xml")]
    hashes={p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in files}
    try: version=importlib.metadata.version("open-source-risk-engine")
    except importlib.metadata.PackageNotFoundError:version="Unknown binding version"
    return {"engine":engine,"bindingVersion":version,"configHashes":hashes,"hash":digest({"files":hashes,"binding":version})}

def effective_market(edits, as_of=DATE):
    rows = snapshot(as_of)
    return {"source":market_source(as_of),"asOf":as_of,"rows":[[d,q,edits.get(str(i),v)] for i,(d,q,v) in enumerate(rows)],"sourceDigest":digest(rows)}

def fcn_market(portfolio):
    rows=[]
    for t in portfolio:
        tid=t.get("id");d=t.findtext("./MarketAndModel/ValuationDate")
        for stock in t.findall("./Underlyings/Stock"):
            for node in stock:
                if node.tag in {"Spot","VolatilityPercent","DividendYieldPercent"}:rows.append([d,tid+"/"+stock.findtext("Ticker")+"/"+node.tag,node.text])
        for node in t.find("MarketAndModel"):
            if node.tag!="ValuationDate":rows.append([d,tid+"/"+node.tag,node.text])
    return {"source":"Custom FCN user-entered/illustrative market inputs; not tradable quotes","asOf":portfolio[0].findtext("./MarketAndModel/ValuationDate"),"rows":rows}

def compact_trades(trades,portfolio):
    out=[]
    for t,xml in zip(trades,portfolio):
        row={k:v for k,v in t.items() if k!="valuation"}
        raw=ET.tostring(xml,encoding="unicode")
        economics=copy.deepcopy(xml)
        if t["tradeType"]==FCN_TYPE:
            m=economics.find("MarketAndModel");economics.remove(m)
            for stock in economics.findall("./Underlyings/Stock"):
                for node in list(stock):
                    if node.tag in {"Spot","VolatilityPercent","DividendYieldPercent"}:stock.remove(node)
        env=economics.find("./Envelope/AdditionalFields/portfolio_id")
        if env is not None:env.text=""
        row.update(xml=raw,economicsHash=digest(ET.tostring(economics,encoding="unicode")))
        out.append(row)
    return out

def portfolio_xml(capture,ids=None):
    p=ET.Element("Portfolio")
    for t in capture["trades"]:
        if ids is None or t["tradeId"] in ids:p.append(ET.fromstring(t["xml"]))
    return p

def get_values(portfolio,trades,currency,edits,runner,label,as_of=DATE):
    r=run_portfolio(portfolio,currency,edits,runner,label,npv_only=True,as_of=as_of)
    return r,valuation_values(r,trades)

def fcn_bump(portfolio,currency,all_risk):
    """Per-stock/common risk shocks. Matching seed per path gives common random numbers."""
    factors=[]; sensitivities={}; stress={}
    for t in portfolio:
        tid=t.get("id");base=price_trade(t,currency)["reports"]["npv.csv"][0]["NPV(Base)"]
        def pv(change):
            clone=copy.deepcopy(t);change(clone)
            return price_trade(clone,currency,risk_scenario=True)["reports"]["npv.csv"][0]["NPV(Base)"]
        def apply(clone,path,change):
            node=clone.find(path);node.text=str(change(float(node.text)))
        def bump(path,amount,mult=False):
            return lambda clone:apply(clone,path,lambda v:v*(1+amount) if mult else v+amount)
        def stress_change(clone):
            for j in range(1,4):
                apply(clone,f"./Underlyings/Stock[{j}]/Spot",lambda x:x*.90)
                apply(clone,f"./Underlyings/Stock[{j}]/VolatilityPercent",lambda x:x+5)
            apply(clone,"./MarketAndModel/HKDInterestRatePercent",lambda x:x+.50)
            apply(clone,"./MarketAndModel/IssuerDiscountSpreadBP",lambda x:x+50)
        stress[tid]=pv(stress_change)-base
        if not all_risk:continue
        row={}
        def add(risk,key,value,unit):
            factors.append({"tradeId":tid,"risk":risk,"factor":key,"value":value,"unit":unit})
        for j,s in enumerate(t.findall("./Underlyings/Stock"),1):
            ticker=s.findtext("Ticker");path=f"./Underlyings/Stock[{j}]"
            u=pv(bump(path+"/Spot",.01,True));d=pv(bump(path+"/Spot",-.01,True))
            add("Equity delta",ticker,(u-d)/2,"P&L / 1% spot")
            add("Equity gamma",ticker,u+d-2*base,"Second difference / ±1% spot")
            add("Vega",ticker,pv(bump(path+"/VolatilityPercent",1))-base,"P&L / +1 vol point")
            add("Dividend",ticker,pv(bump(path+"/DividendYieldPercent",.01))-base,"P&L / +1bp")
        # Portfolio-wide parallel shocks are revalued jointly, not summed across nonlinear factors.
        def parallel(clone,tag,change):
            for j in range(1,4):apply(clone,f"./Underlyings/Stock[{j}]/"+tag,change)
        u=pv(lambda c:parallel(c,"Spot",lambda x:x*1.01));d=pv(lambda c:parallel(c,"Spot",lambda x:x*.99))
        row["delta"]=(u-d)/2;row["gamma"]=u+d-2*base
        row["vega"]=pv(lambda c:parallel(c,"VolatilityPercent",lambda x:x+1))-base
        row["dv01"]=pv(bump("./MarketAndModel/HKDInterestRatePercent",.01))-base
        add("Rate","HKD",row["dv01"],"P&L / +1bp")
        add("Issuer spread","Issuer",pv(bump("./MarketAndModel/IssuerDiscountSpreadBP",1))-base,"P&L / +1bp")
        for key in ("Correlation12","Correlation13","Correlation23"):
            try:val=pv(bump("./MarketAndModel/"+key,.01))-base
            except ValueError:val=None
            add("Correlation",key,val,"P&L / +0.01; unavailable if invalid PSD")
        sensitivities[tid]=row
    return sensitivities,stress,factors

def ore_risk(portfolio,trades,currency,edits,runner,base,full,compute_stress,as_of=DATE):
    sensitivities={};stress={};details=[]
    def shock(specs,label):
        changed,n=apply_shocks(edits,specs,as_of)
        if not n:return {}
        _,v=get_values(portfolio,trades,currency,changed,runner,label,as_of)
        return {tid:(x["npvBase"]-base[tid]["npvBase"] if finite(x.get("npvBase")) is not None and finite(base.get(tid,{}).get("npvBase")) is not None else None) for tid,x in v.items()}
    def safe_shock(specs,label):
        try:return shock(specs,label)
        except Exception as e:details.append({"step":label,"error":str(e)[:350]});return {}
    if compute_stress:stress=safe_shock(STRESS,"CONTROL_STRESS")
    if full:
        u=safe_shock([{"kind":"equity","size":1}],"EQ_UP");d=safe_shock([{"kind":"equity","size":-1}],"EQ_DOWN")
        factors={key:safe_shock([{"kind":kind,"size":size}],"CONTROL_"+key) for key,kind,size in (("dv01","rates",1),("cs01","credit",1),("fxa","fx",1),("vega","logvol",1),("normalVega","normalvol",1))}
        for t in trades:
            tid=t["tradeId"];up=u.get(tid);down=d.get(tid)
            sensitivities[tid]={"delta":(up-down)/2 if up is not None and down is not None else None,"gamma":up+down if up is not None and down is not None else None,**{k:v.get(tid) for k,v in factors.items()}}
    return sensitivities,stress,details

def assumed_var(sens,ids):
    exposures={k:strict([sens.get(i,{}).get(k) for i in ids]) for k in FACTOR_SIGMA}
    if any(v is None for v in exposures.values()):return {}
    sd=math.sqrt(sum((v*FACTOR_SIGMA[k])**2 for k,v in exposures.items()))
    z=NormalDist().inv_cdf(.99)
    return {"var":sd*z,"es":sd*math.exp(-z*z/2)/math.sqrt(2*math.pi)/.01,"confidence":.99,"days":1,"assumedDailyFactorVol":FACTOR_SIGMA,"model":"Illustrative delta-normal independent factors, zero correlations; not calibrated."}

def calculate(trades,b,scope,currency,edits,runner,name,full=False,compute_stress=True,as_of=DATE):
    if not trades:raise ValueError("No trades in selected scope.")
    engine=mode_for(trades);portfolio=build_portfolio(trades)
    if engine=="FCN":edits={}
    result,values=get_values(portfolio,trades,currency,edits,runner,"CONTROL_BASE",as_of)
    if not any(finite(x.get("npvBase")) is not None for x in values.values()):raise ValueError("No usable base-currency NPVs; no snapshot saved.")
    sens={};stress={};factors=[];errors=[]
    if engine=="FCN" and (compute_stress or full):
        try:sens,stress,factors=fcn_bump(portfolio,currency,full)
        except Exception as e:errors.append({"step":"FCN bump","error":str(e)[:350]})
    elif engine=="ORE":sens,stress,errors=ore_risk(portfolio,trades,currency,edits,runner,values,full,compute_stress,as_of)
    market=fcn_market(portfolio) if engine=="FCN" else effective_market(edits,as_of)
    capture={"id":uid(),"name":name,"created":stamp(),"scope":scope,"currency":currency,"engine":engine,"revision":b["revision"],
             "valuationDate":result["valuationDate"],"runId":result["runId"],"trades":compact_trades(trades,portfolio),"values":values,
             "sensitivities":sens,"stress":stress,"factors":factors,"diagnostics":errors,"stressSpec":STRESS if engine=="ORE" else "Equities -10%, vol +5 points, HKD rates +50bp, issuer spread +50bp",
             "var":assumed_var(sens,[t["tradeId"] for t in trades]) if engine=="ORE" and full else {},
             "provenance":provenance(engine),"marketEdits":edits,"marketId":digest(market),
             "npvReport":result.get("reports",{}).get("npv",result.get("reports",{}).get("npv.csv",[]))}
    return safe_json(capture),market

def public_capture(capture,conn,dim="portfolio"):
    return {**{k:v for k,v in capture.items() if k not in ("trades","marketEdits","values","npvReport","advancedReferences")},
            "advancedReferences":[{k:v.get(k) for k in ("label","runId","date","currency","reportCounts","input")} for v in capture.get("advancedReferences",{}).values()],"measures":measures(capture),"cube":cube(capture,dim),"limits":evaluate(capture,limit_list(conn)),
            "trades":[{**{k:v for k,v in t.items() if k not in ("xml","fields")},"valuation":capture["values"].get(t["tradeId"]),
                       "sensitivities":capture["sensitivities"].get(t["tradeId"]),"stressPnl":capture["stress"].get(t["tradeId"])} for t in capture["trades"]]}

def register_control_routes(app,runner,run_lock):
    app.config.setdefault("CONTROL_DB",Path(__file__).with_name(".mm_data")/"risk_control.sqlite3")
    def db():return storage(app.config["CONTROL_DB"])
    def handle(f):
        from functools import wraps
        @wraps(f)
        def invoke(*a,**kw):
            try:return f(*a,**kw)
            except (ValueError,TypeError,KeyError,OverflowError) as exc:return jsonify(error=str(exc)),400
            except ImportError:return jsonify(error="ORE Python bindings unavailable. Install the MM runtime first."),503
            except Exception as exc:app.logger.exception("Risk control request failed");return jsonify(error=str(exc)),500
        return invoke
    @bp.get("/risk-control")
    def page():return render_template("risk_control.html",active_page="control")
    @bp.get("/api/control")
    @handle
    def overview():
        b,_,_=load_book(app,"")
        with db() as conn:
            return jsonify({"portfolios":b["portfolios"],"revision":b["revision"],"bookCount":len(b["trades"]),"captures":capture_list(conn),"limits":limit_list(conn),"breaches":breach_list(conn),"metricLabels":METRICS,"dimensions":DIMENSIONS,"audit":[{"created":r["created"],"action":r["action"],"details":json.loads(r["payload"])} for r in conn.execute("SELECT * FROM audit ORDER BY created DESC LIMIT 100")]})
    @bp.post("/api/control/capture")
    @handle
    def save():
        p=request.get_json(silent=True) or {};scope=p.get("portfolio","");scope=portfolio_name(scope) if scope else ""
        currency=reporting(p.get("currency","USD"));name=text_field(p.get("name") or "Portfolio valuation","snapshot name")
        with run_lock:
            b,trades,saved=load_book(app,scope)
            if p.get("fcnInputs"):
                from market_governance import fcn_inputs
                trades=fcn_inputs(trades,p["fcnInputs"])
            edits=normalize_edits(p.get("marketEdits",{})) if mode_for(trades)=="ORE" else {}
            capture,market=calculate(trades,b,scope,currency,edits,runner,name,bool(p.get("fullRisk")),bool(p.get("stress",True)),market_date(p.get("asOf",DATE)))
            capture["monitoring"]=bool(p.get("monitoring",True))
            capture["advancedReferences"]={k:v for k,v in saved.items() if k.startswith("advanced_") and capture["engine"]=="ORE" and v.get("revision")==b["revision"] and (v.get("portfolio") or "")==scope and v.get("currency")==currency and v.get("date")==capture["valuationDate"] and v.get("marketSignature")==signature(edits)}
            with database(app.config["BLOTTER_DB"]) as book_conn:
                if revision(book_conn)!=b["revision"]:raise ValueError("Book changed during calculation. Retry; no snapshot saved.")
            with db() as conn:
                market_store(conn,market);summary=store_capture(conn,safe_json(capture))
                return jsonify(summary),201
    @bp.get("/api/control/capture/<cid>")
    @handle
    def detail(cid):
        with db() as conn:return jsonify(public_capture(capture_read(conn,cid),conn,request.args.get("dimension","portfolio")))
    @bp.get("/api/control/capture/<cid>/export")
    @handle
    def export(cid):
        with db() as conn:
            c=capture_read(conn,cid)
            return jsonify({"capture":c,"market":market_read(conn,c["marketId"])})
    @bp.post("/api/control/limits")
    @handle
    def create_limit():
        p=request.get_json(silent=True) or {};scope=p.get("scope","");scope=portfolio_name(scope) if scope else ""
        key=p.get("metric")
        if key not in METRICS:raise ValueError("Choose a supported metric.")
        threshold=float(p.get("threshold",0));warning=float(p.get("warning",80))
        if not math.isfinite(threshold) or not 0<threshold<1e30 or not 0<warning<100:raise ValueError("Positive finite limit and warning percentage below 100 required.")
        lim={"id":uid(),"name":text_field(p.get("name"),"limit name"),"scope":scope,"currency":reporting(p.get("currency","USD")),"metric":key,"threshold":threshold,"warning":warning,"enabled":True,"created":stamp()}
        with db() as conn:
            conn.execute("INSERT INTO limits VALUES (?,?)",(lim["id"],encode(lim)));append_audit(conn,"LIMIT_CREATED",lim)
        return jsonify(lim),201
    @bp.patch("/api/control/limits/<lid>")
    @handle
    def toggle_limit(lid):
        p=request.get_json(silent=True) or {}
        if not isinstance(p.get("enabled"),bool):raise ValueError("Choose enabled or disabled.")
        with db() as conn:
            lim=next((x for x in limit_list(conn) if x["id"]==lid),None)
            if not lim:raise ValueError("Limit not found.")
            lim["enabled"]=p["enabled"];conn.execute("UPDATE limits SET definition=? WHERE id=?",(encode(lim),lid));append_audit(conn,"LIMIT_STATUS",lim)
        return jsonify(lim)
    @bp.post("/api/control/breaches/<bid>/acknowledge")
    @handle
    def acknowledge(bid):
        p=request.get_json(silent=True) or {};actor=text_field(p.get("actor"),"reviewer",80);note=text_field(p.get("note"),"remediation note",1500)
        with db() as conn:
            r=next((x for x in breach_list(conn) if x["id"]==bid),None)
            if not r or r["state"]=="RESOLVED":raise ValueError("Open breach not found.")
            r["state"]="ACKNOWLEDGED";r["notes"].append({"actor":actor,"note":note,"created":stamp()})
            conn.execute("UPDATE breaches SET record=? WHERE id=?",(encode(r),bid));append_audit(conn,"BREACH_ACKNOWLEDGED",{"id":bid,"actor":actor,"note":note})
        return jsonify(r)
    @bp.post("/api/control/preview")
    @handle
    def preview():
        p=request.get_json(silent=True) or {};tid,sid,scope,fields=validate_booking(p)
        currency=reporting(p.get("currency","USD"))
        with run_lock:
            b,trades,_=load_book(app,scope)
            if any(t["tradeId"]==tid for t in b["trades"]):raise ValueError("Preview requires a unique unbooked trade ID.")
            from product_samples import catalog
            sample=catalog()[sid]
            candidate={"tradeId":tid,"sampleId":sid,"portfolio":scope,"fields":fields,"assetClass":sample["assetClass"],"tradeType":sample["tradeType"],"label":sample["label"],"counterparty":"","nettingSet":"","contractCurrencies":[]}
            after=trades+[candidate];mode=mode_for(after);edits=normalize_edits(p.get("marketEdits",{})) if mode=="ORE" else {}
            full=bool(p.get("fullRisk"));run_stress=bool(p.get("stress",True))
            as_of=market_date(p.get("asOf",DATE))
            a,_=calculate(after,b,scope,currency,edits,runner,"Hypothetical after trade",full,run_stress,as_of)
            if trades:
                before,_=calculate(trades,b,scope,currency,edits,runner,"Before trade",full,run_stress,as_of)
                if before["valuationDate"]!=a["valuationDate"]:raise ValueError("Preview as-of mismatch.")
                bm=measures(before)
                bnpv=strict([before["values"].get(t["tradeId"],{}).get("npvBase") for t in trades])
            else:
                before={**a,"trades":[],"values":{},"sensitivities":{},"stress":{},"var":{}}
                bm={k:0. if v is not None else None for k,v in measures(a).items()};bnpv=0.
            am=measures(a);an=strict([a["values"].get(t["tradeId"],{}).get("npvBase") for t in after])
            bm["netNpv"]=bnpv;am["netNpv"]=an
            metrics=[{"metric":k,"before":bm[k],"after":v,"increment":v-bm[k] if v is not None and bm[k] is not None else None} for k,v in am.items()]
            with database(app.config["BLOTTER_DB"]) as bc:
                if revision(bc)!=b["revision"]:raise ValueError("Trade book changed during preview. Rerun.")
            with db() as conn:checks=evaluate(a,limit_list(conn))
            return jsonify({"tradeId":tid,"portfolio":scope,"currency":currency,"valuationDate":a["valuationDate"],"metrics":metrics,"limits":checks,"diagnostics":a["diagnostics"],"booked":False,"note":"Hypothetical valuation only; limits evaluated for this scope, no booking, approval or persisted breach. PFE/margin not modeled in this preview."})
    app.register_blueprint(bp)
