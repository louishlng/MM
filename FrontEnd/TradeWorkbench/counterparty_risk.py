"""Counterparty, CSA, collateral and exposure analytics over coherent valuation snapshots."""
from __future__ import annotations
from collections import defaultdict
import copy,json,csv,io,math
from datetime import date,timedelta
from flask import Blueprint,request,jsonify,render_template
from control_core import *
from risk_control import reporting,text_field
from governance_core import csv_records
from counterparty_core import *
bp=Blueprint("ccr",__name__)
def schema(c):
    c.executescript("""CREATE TABLE IF NOT EXISTS ccr_register(id TEXT PRIMARY KEY,created TEXT NOT NULL,kind TEXT NOT NULL,record TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS ccr_runs(id TEXT PRIMARY KEY,created TEXT NOT NULL,record BLOB NOT NULL);""")
def register(c,kind,record):
    r={**record,"id":uid(),"created":stamp(),"kind":kind}
    c.execute("INSERT INTO ccr_register VALUES (?,?,?,?)",(r["id"],r["created"],kind,encode(r)));append_audit(c,"CCR_"+kind,r);return r
def records(c,kind):
    return [json.loads(r[0]) for r in c.execute("SELECT record FROM ccr_register WHERE kind=? ORDER BY created DESC",(kind,))]
def active(c,capture):
    sets=netting_sets(capture);ids={g["setKey"] for g in sets};asof=capture["valuationDate"];ccy=capture["currency"]
    a={};b={};p={};limits={}
    for r in records(c,"AGREEMENT"):
        # Effective date precedence even when an earlier-date agreement is entered later.
        k=r["setKey"]
        if k in ids and r["currency"]==ccy and r["effectiveDate"]<=asof:
            if k not in a or (r["effectiveDate"],r["created"])>(a[k]["effectiveDate"],a[k]["created"]):a[k]=r
    for r in records(c,"BALANCE"):
        if r["setKey"] in ids and r["currency"]==ccy and r["asOf"]==asof:b.setdefault(r["setKey"],r)
    for r in records(c,"PARENT"):
        if r["effectiveDate"]<=asof and (r["counterparty"] not in p or (r["effectiveDate"],r["created"])>(p[r["counterparty"]]["effectiveDate"],p[r["counterparty"]]["created"])):p[r["counterparty"]]=r
    for r in records(c,"LIMIT"):
        if r["currency"]==ccy and r["effectiveDate"]<=asof:limits.setdefault((r["target"],r["metric"]),r)
    return sets,a,b,{k:r["parent"] for k,r in p.items()},list(limits.values())
def get_current(c,capture):
    sets,a,b,p,limits=active(c,capture);current=current_exposure(sets,a,b,p,capture["currency"])
    parents=defaultdict(list)
    for r in current:parents[r["parent"]].append(r)
    group=[{"parent":k,"sets":len(v),"trades":sum(x["tradeCount"] for x in v),"currentExposure":strict([x["currentExposure"] for x in v]),"grossPositive":strict([x["grossPositive"] for x in v]),"fundingOutflowKnown":sum(x["fundingOutflow"] or 0 for x in v),"marginCoverage":sum(x["fundingOutflow"] is not None for x in v)} for k,v in sorted(parents.items())]
    return {"current":current,"groups":group,"limits":limit_checks(limits,current),"agreements":a,"balances":b,"definitions":limits,
            "summary":{"tradeCount":sum(x["tradeCount"] for x in current),"markCoverage":sum(x["coverage"] for x in current),"exposure":strict([x["currentExposure"] for x in current]),"grossPositive":strict([x["grossPositive"] for x in current]),"marginOutflowKnown":sum(r["fundingOutflow"] or 0 for r in current),"marginCoverage":sum(r["fundingOutflow"] is not None for r in current)},
            "note":"Exposure based on saved marks; no legal determination by MM. Unconfirmed sets gross; CSA with missing dated balance unavailable. FCN note gross asset mark is not OTC closeout."}
def save_run(c,kind,capture,data):
    summary={"id":uid(),"kind":kind,"created":stamp(),"captureId":capture["id"],"asOf":capture["valuationDate"],"currency":capture["currency"],"scope":capture["scope"]}
    r=attach_report_header(data,summary)
    c.execute("INSERT INTO ccr_runs VALUES (?,?,?)",(summary["id"],summary["created"],packed(r)));append_audit(c,"CCR_RUN_"+kind,summary)
    return r
def decode_ccr_run(c,row):
    data=unpack(row["record"])
    if not data.get("summary",{}).get("id"):
        # v1.9 CURRENT reports could overwrite the report header with measurement summary.
        old=data.get("summary",{});metadata=None
        for entry in c.execute("SELECT payload FROM audit WHERE action='CCR_RUN_CURRENT' ORDER BY created DESC"):
            r=json.loads(entry[0])
            if r.get("id")==row["id"]:metadata=r;break
        data=attach_report_header(data,metadata or {"id":row["id"],"kind":"CURRENT","created":row["created"],"captureId":None,"asOf":None,"currency":None,"scope":None,"legacyHeaderUnavailable":True})
    return data
def target(c,capture,key):
    g=next((x for x in netting_sets(capture) if x["setKey"]==key),None)
    if not g:raise ValueError("Select a set from the saved valuation snapshot.")
    return g
def integer(v,lo,hi,name):
    x=number(v,lo,hi,name)
    if x!=int(x):raise ValueError(name+" must be a whole number of days.")
    return int(x)
def register_ccr_routes(app,runner,run_lock):
    def db():return storage(app.config["CONTROL_DB"])
    def handle(f):
        from functools import wraps
        @wraps(f)
        def w(*a,**kw):
            try:return f(*a,**kw)
            except (ValueError,TypeError,KeyError,OverflowError) as e:return jsonify(error=str(e)),400
            except Exception as e:app.logger.exception("CCR request failed");return jsonify(error=str(e)),500
        return w
    @bp.get("/counterparty-risk")
    def page():return render_template("counterparty_risk.html",active_page="ccr")
    @bp.get("/api/ccr")
    @handle
    def overview():
        with db() as c:
            schema(c);return jsonify(captures=capture_list(c),runs=[decode_ccr_run(c,r)["summary"] for r in c.execute("SELECT * FROM ccr_runs ORDER BY created DESC LIMIT 100")],register=[json.loads(r[0]) for r in c.execute("SELECT record FROM ccr_register ORDER BY created DESC LIMIT 200")])
    @bp.get("/api/ccr/capture/<cid>")
    @handle
    def detail(cid):
        with db() as c:
            schema(c);a=capture_read(c,cid);data=get_current(c,a)
            return jsonify({**data,"capture":{"id":a["id"],"asOf":a["valuationDate"],"currency":a["currency"],"engine":a["engine"],"scope":a["scope"]},
                            "nativeReferences":[{"name":k,"runId":v.get("runId"),"reportCounts":v.get("reportCounts"),"input":v.get("input")} for k,v in a.get("advancedReferences",{}).items()]})
    @bp.post("/api/ccr/parent")
    @handle
    def parent():
        p=request.get_json(silent=True) or {};cp=text_field(p["counterparty"],"counterparty");parent=text_field(p["parent"],"parent group")
        date.fromisoformat(p["effectiveDate"])
        with db() as c:
            schema(c)
            a=capture_read(c,p["captureId"])
            if cp=="UNASSIGNED" or cp not in {g["counterparty"] for g in netting_sets(a)}:raise ValueError("Counterparty identity not in selected snapshot.")
            return jsonify(register(c,"PARENT",{"counterparty":cp,"parent":parent,"effectiveDate":p["effectiveDate"],"reviewer":text_field(p["reviewer"],"reviewer"),"source":text_field(p["source"],"reference",500)})),201
    @bp.post("/api/ccr/agreement")
    @handle
    def agreement():
        p=request.get_json(silent=True) or {};date.fromisoformat(p["effectiveDate"]);legal=p.get("legalNetting") is True;csa=p.get("csa") is True
        if csa and not legal:raise ValueError("CSA offset requires independently attested legal netting.")
        with db() as c:
            schema(c);a=capture_read(c,p["captureId"]);g=target(c,a,p["setKey"])
            if (legal or csa) and (not g["identified"] or g["noteOnly"]):raise ValueError("Cannot attest OTC netting for unidentified sets or custom issuer note marks.")
            r={"setKey":g["setKey"],"counterparty":g["counterparty"],"nettingSet":g["nettingSet"],"currency":a["currency"],"effectiveDate":p["effectiveDate"],
               "legalNetting":legal,"csa":csa,"receiveThreshold":number(p.get("receiveThreshold",0)),"postThreshold":number(p.get("postThreshold",0)),"mta":number(p.get("mta",0)),
               "frequencyDays":integer(p.get("frequencyDays",1),1,365,"margin frequency"),"settlementLagDays":integer(p.get("settlementLagDays",1),0,30,"settlement lag"),"mporDays":integer(p.get("mporDays",10),0,180,"MPOR"),
               "reviewer":text_field(p["reviewer"],"reviewer"),"source":text_field(p["source"],"legal agreement reference",500)}
            return jsonify(register(c,"AGREEMENT",r)),201
    @bp.post("/api/ccr/balance")
    @handle
    def balance():
        p=request.get_json(silent=True) or {}
        with db() as c:
            schema(c);a=capture_read(c,p["captureId"]);g=target(c,a,p["setKey"]);lots=[]
            if p.get("zeroBalance") is not True:
                for row in csv_records(p.get("csv"),("asset","currency","direction","amount","fxToBase","haircutPct","eligible")):
                    if row["eligible"].lower() not in ("true","false","1","0"):raise ValueError("eligible must be true or false.")
                    lots.append({"asset":text_field(row["asset"],"asset identifier"),"currency":reporting(row["currency"]),"direction":row["direction"].upper(),
                                 "amount":number(row["amount"]),"fxToBase":number(row["fxToBase"],.00000001,1e8),"haircutPct":number(row["haircutPct"],0,100),"eligible":row["eligible"].lower() in ("true","1")})
            effective_balance(lots,a["currency"])
            r=register(c,"BALANCE",{"setKey":g["setKey"],"counterparty":g["counterparty"],"asOf":a["valuationDate"],"currency":a["currency"],"lots":lots,"explicitZero":not lots,
                                    "reviewer":text_field(p["reviewer"],"operator"),"source":text_field(p["source"],"custodian balance reference",500)})
            return jsonify(r),201
    @bp.post("/api/ccr/limit")
    @handle
    def limit():
        p=request.get_json(silent=True) or {}
        with db() as c:
            schema(c);a=capture_read(c,p["captureId"]);current=get_current(c,a)["current"];valid={r["setKey"] for r in current}|{"GROUP:"+r["parent"] for r in current}
            if p["target"] not in valid or p["metric"] not in ("CURRENT","PFE"):raise ValueError("Select supported target and measure.")
            r=register(c,"LIMIT",{"target":p["target"],"metric":p["metric"],"currency":a["currency"],"effectiveDate":a["valuationDate"],"threshold":number(p["threshold"],.000001),"warning":number(p.get("warning",80),.01,99.99),"reviewer":text_field(p["reviewer"],"reviewer")})
            return jsonify(r),201
    @bp.post("/api/ccr/current")
    @handle
    def capture_current():
        p=request.get_json(silent=True) or {}
        with db() as c:schema(c);a=capture_read(c,p["captureId"]);return jsonify(save_run(c,"CURRENT",a,get_current(c,a))),201
    @bp.post("/api/ccr/exposure")
    @handle
    def exposure():
        p=request.get_json(silent=True) or {};q=number(p.get("confidence",.95),.5,.99,"confidence")
        if q not in (.95,.975,.99):raise ValueError("Choose 95%, 97.5% or 99%.")
        mode=p.get("mode","static")
        if mode not in ("static","lagged"):raise ValueError("Choose static collateral or lagged VM approximation.")
        source=text_field(p.get("source"),"simulation source and model",500);joint=p.get("joint") is True
        if p.get("attested") is not True:raise ValueError("Attest that imported paths are netted marks in the selected currency/as-of and IDs align when joint aggregation is enabled.")
        hazard=number(p.get("hazardPct",2),0,100,"flat annual hazard")/100;recovery=number(p.get("recoveryPct",40),0,100,"recovery")/100;discount=number(p.get("discountPct",3),-20,100,"discount rate")/100
        stress={"positiveMarkPct":number(p.get("positiveMarkPct",20),0,500),"haircutAddPct":number(p.get("haircutAddPct",10),0,100),"hazardMultiplier":number(p.get("hazardMultiplier",2),1,20)}
        with db() as c:
            schema(c);a=capture_read(c,p["captureId"]);data=get_current(c,a)
            eligible={r["setKey"] for r in data["current"] if r["legalNetting"] and not r["noteOnly"] and r["currentExposure"] is not None}
            paths=parse_paths(p.get("csv"),a["currency"],a["valuationDate"],eligible)
            if len(paths)*max(len(g) for g in paths.values())>4000:raise ValueError("Too many set/horizon combinations.")
            base=profiles(paths,data["current"],a["valuationDate"],q,mode,{"positiveMarkPct":0,"hazardMultiplier":1},hazard,recovery,discount,joint)
            stressed=copy.deepcopy(data["current"])
            for r in stressed:
                if r["setKey"] not in paths:continue
                b=data["balances"].get(r["setKey"])
                if b and r["csa"]:r["stressedCollateral"]=effective_balance(b["lots"],a["currency"],stress["haircutAddPct"])
                signed=(r.get("stressedCollateral") or r.get("collateral") or {}).get("signed",0) if r["csa"] else 0
                mark=r["netMark"]+max(r["netMark"],0)*stress["positiveMarkPct"]/100;r["currentExposure"]=max(mark-signed,0)
            shocked=profiles(paths,stressed,a["valuationDate"],q,mode,stress,hazard,recovery,discount,joint)
            definitions=[r for r in data["definitions"] if r["metric"]!="PFE"]+[r for r in data["definitions"] if r["metric"]=="PFE"]
            result={"base":base,"stress":shocked,"stressAssumptions":stress,"confidence":q,"marginMode":mode,"source":source,"jointAttested":joint,"hazard":hazard,"recovery":recovery,"discount":discount,
                    "coverage":{"setsInSnapshot":len(data["current"]),"setsWithPaths":len(paths),"pathRows":sum(len(x) for g in paths.values() for x in g.values())},
                    "current":data["current"],"limits":limit_checks(definitions,data["current"],base),"stressLimits":limit_checks(definitions,stressed,shocked),
                    "inputCsv":p["csv"],"note":"Empirical EE/ENE/PFE of user-supplied netted path marks; static or simplified lagged VM with calendar-day frequency/settlement and MPOR freeze. Joint parent PFE only when full population and common paths align. Flat independent CVA is a sensitivity proxy, not regulatory CVA. Joint positive mark/haircut/hazard stress is not stochastic wrong-way risk."}
            return jsonify(save_run(c,"EXPOSURE",a,result)),201
    @bp.post("/api/ccr/liquidity")
    @handle
    def liquidity():
        p=request.get_json(silent=True) or {};opening=number(p.get("opening",0),0,1e30,"opening liquidity")
        with db() as c:
            schema(c);a=capture_read(c,p["captureId"]);data=get_current(c,a)
            flows=[]
            for r in data["current"]:
                call=r["variationMarginCall"]
                if call is not None and call!=0:
                    d=date.fromisoformat(a["valuationDate"])+timedelta(days=r["agreement"]["settlementLagDays"])
                    flows.append({"date":d.isoformat(),"currency":a["currency"],"amount":call,"source":"Estimated cash-equivalent CSA VM; not actual margin instruction","setKey":r["setKey"],"included":call<0 or p.get("includeReceived") is True})
            if p.get("csv","").strip():
                for row in csv_records(p["csv"],("date","currency","amount","source")):
                    if row["currency"]!=a["currency"] or date.fromisoformat(row["date"])<date.fromisoformat(a["valuationDate"]):raise ValueError("Liquidity flows must match reporting currency and be on/after valuation date.")
                    amt=number(row["amount"],-1e30,1e30,"cashflow amount")
                    flows.append({"date":row["date"],"currency":row["currency"],"amount":amt,"source":text_field(row["source"],"cashflow evidence",500),"included":amt<0 or p.get("includeReceived") is True})
            timeline=[];balance=opening
            for d in sorted({f["date"] for f in flows}):
                rows=[f for f in flows if f["date"]==d];out=sum(-x["amount"] for x in rows if x["amount"]<0);inc=sum(x["amount"] for x in rows if x["amount"]>0 and x["included"]);balance+=inc-out
                timeline.append({"date":d,"outflows":out,"includedInflows":inc,"excludedInflows":sum(x["amount"] for x in rows if x["amount"]>0 and not x["included"]),"liquidityBalance":balance,"fundingGap":max(-balance,0)})
            result={"openingLiquidity":opening,"includeReceived":p.get("includeReceived") is True,"flows":flows,"timeline":timeline,"peakFundingGap":max([0]+[x["fundingGap"] for x in timeline]),"marginCoverage":data["summary"]["marginCoverage"],"setCount":len(data["current"]),"note":"User-supplied planned flows and known estimated VM only; no IM forecast or accounting ledger. Unmeasured margin is not zero. Excluded contingent receipts by default."}
            return jsonify(save_run(c,"LIQUIDITY",a,result)),201
    @bp.get("/api/ccr/run/<rid>")
    @handle
    def saved(rid):
        with db() as c:
            schema(c);r=c.execute("SELECT * FROM ccr_runs WHERE id=?",(rid,)).fetchone()
            if not r:raise ValueError("CCR run not found.")
            return jsonify(decode_ccr_run(c,r))
    @bp.get("/api/ccr/native/<cid>")
    @handle
    def native(cid):
        with db() as c:schema(c);a=capture_read(c,cid);return jsonify(a.get("advancedReferences",{}))
    app.register_blueprint(bp)
