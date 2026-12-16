"""Saved scenario library and asynchronous full portfolio repricing on immutable snapshots."""
from __future__ import annotations
import copy, json, math, threading, xml.etree.ElementTree as ET
from flask import Blueprint,request,jsonify,render_template
from archive_store import sync_archive
from control_core import *
from stress_core import *
from risk_control import reporting,text_field,portfolio_xml,get_values
from market_governance import replay_guard,current_edits_from_market
from portfolio_analytics import apply_shocks,quote_info
from product_samples import DATE
from custom_fcn import price_trade
bp=Blueprint("stress",__name__)
JOBS={};LOCK=threading.Lock()
def schema(c):
    c.executescript("""CREATE TABLE IF NOT EXISTS scenarios(id TEXT PRIMARY KEY,created TEXT NOT NULL,record TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS stress_runs(id TEXT PRIMARY KEY,created TEXT NOT NULL,record BLOB NOT NULL);""")
def library(c):
    return PRESETS+[json.loads(r[0]) for r in c.execute("SELECT record FROM scenarios ORDER BY created DESC")]
def ore_shocked(edits,shocks,as_of=DATE):
    existing={k:v for k,v in shocks.items() if k not in ("commodity","correlation","logvol","normalvol")}
    current=dict(edits);coverage={}
    # Apply individually in fixed order and detect missing risk factor quotes.
    for k,v in existing.items():
        current,n=apply_shocks(current,[{"kind":k,"size":v}],as_of);coverage[k]=n
    for k in ("commodity","correlation","logvol","normalvol"):
        if k not in shocks:continue
        count=0
        for i,q in enumerate(quote_info(as_of)):
            if q["value"] is None:continue
            parts=q.get("parts",[])
            is_relative_smile=q["family"]=="FX_OPTION" and parts and parts[-1].upper().endswith(("RR","BF"))
            absolute_vol=(k=="logvol" and q["kind"]=="RATE_LNVOL" or k=="normalvol" and q["kind"]=="RATE_NVOL") and not is_relative_smile
            if (k=="commodity" and q["family"] in ("COMMODITY","COMMODITY_FWD") and q["kind"]=="PRICE") or (k=="correlation" and q["family"]=="CORRELATION" and q["kind"]=="RATE") or absolute_vol:
                x=float(current.get(str(i),q["value"]));v=x*(1+shocks[k]/100) if k=="commodity" else x+shocks[k]/100 if k=="logvol" else x+shocks[k]/10000 if k=="normalvol" else x+shocks[k]
                if not math.isfinite(v) or (k=="correlation" and not -1<=v<=1) or (absolute_vol and v<0):raise ValueError("Shock creates invalid correlation/absolute volatility/market quote; not clipped.")
                current[str(i)]=format(v,".17g");count+=1
        coverage[k]=count
    missing=[k for k,n in coverage.items() if not n]
    if missing:raise ValueError("No supported source quotes for: "+", ".join(missing))
    return current,coverage
def fcn_shock(t,shocks):
    x=copy.deepcopy(t)
    def change(path,fun):
        node=x.find(path);node.text=str(fun(float(node.text)))
    for k,v in shocks.items():
        if k in ("equity","logvol","dividend"):
            for i in range(1,4):
                tag={"equity":"Spot","logvol":"VolatilityPercent","dividend":"DividendYieldPercent"}[k]
                change(f"./Underlyings/Stock[{i}]/{tag}",lambda a:a*(1+v/100) if k=="equity" else a+v if k=="logvol" else a+v/100)
        elif k=="rates":change("./MarketAndModel/HKDInterestRatePercent",lambda a:a+v/100)
        elif k in ("credit","issuer"):change("./MarketAndModel/IssuerDiscountSpreadBP",lambda a:a+v)
        elif k=="fx":change("./MarketAndModel/HKDPerUSD",lambda a:a*(1+v/100))
        elif k=="correlation":
            for name in ("Correlation12","Correlation13","Correlation23"):change("./MarketAndModel/"+name,lambda a:a+v)
    return x
def register_stress_routes(app,runner,run_lock):
    def db():return storage(app.config["CONTROL_DB"])
    def handle(f):
        from functools import wraps
        @wraps(f)
        def wrap(*a,**kw):
            try:return f(*a,**kw)
            except (ValueError,TypeError,KeyError,OverflowError) as e:return jsonify(error=str(e)),400
            except Exception as e:app.logger.exception("Enterprise stress request failed");return jsonify(error=str(e)),500
        return wrap
    @bp.get("/stress-testing")
    def page():return render_template("enterprise_stress.html",active_page="stress")
    @bp.get("/api/stress")
    @handle
    def overview():
        with db() as c:
            schema(c)
            return jsonify(scenarios=library(c),captures=capture_list(c),units=SHOCKS,support={k:sorted(v) for k,v in SUPPORT.items()},runs=[unpack(r[0])["summary"] for r in c.execute("SELECT record FROM stress_runs ORDER BY created DESC LIMIT 100")])
    @bp.post("/api/stress/scenario")
    @handle
    def create():
        p=request.get_json(silent=True) or {};category=p.get("category","Hypothetical")
        if category not in ("Hypothetical","Historical supplied shocks"):raise ValueError("Choose a supported scenario type.")
        source=text_field(p.get("source"),"source / scenario rationale",500)
        if category=="Historical supplied shocks":
            from datetime import date
            date.fromisoformat(p["historicalDate"])
        r={"id":uid(),"created":stamp(),"name":text_field(p.get("name"),"scenario name"),"source":source,"category":category,"shocks":validate_shocks(p.get("shocks")),"historicalDate":p.get("historicalDate") if category.startswith("Historical") else None}
        with db() as c:schema(c);c.execute("INSERT INTO scenarios VALUES (?,?,?)",(r["id"],r["created"],encode(r)));append_audit(c,"STRESS_SCENARIO_CREATED",r)
        return jsonify(r),201
    @bp.post("/api/stress/run")
    @handle
    def start():
        p=request.get_json(silent=True) or {}
        with db() as c:
            schema(c);a=capture_read(c,p["captureId"]);market=market_read(c,a["marketId"]);lib={x["id"]:x for x in library(c)}
        replay_guard(a)
        ids=p.get("scenarioIds",[])
        if not isinstance(ids,list) or not 1<=len(ids)<=12 or len(set(ids))!=len(ids) or any(i not in lib for i in ids):raise ValueError("Select 1–12 distinct scenarios.")
        scenarios=[lib[i] for i in ids]
        budget=float(p["lossBudget"]) if p.get("lossBudget") not in (None,"") else None
        if budget is not None and (not math.isfinite(budget) or budget<=0):raise ValueError("Positive finite loss budget required.")
        reverse=p.get("reverse") is True
        if reverse:
            if len(scenarios)!=1 or budget is None:raise ValueError("Reverse stress needs one scenario and loss budget.")
            mult=[float(x) for x in p.get("multipliers",[.5,1,1.5,2,3])]
            if not 1<=len(mult)<=12 or any(not math.isfinite(x) or not 0<x<=10 for x in mult) or len(set(mult))!=len(mult):raise ValueError("Choose 1–12 distinct multipliers >0 and ≤10.")
            scenarios=[{**scenarios[0],"multiplier":x,"shocks":{k:v*x for k,v in scenarios[0]["shocks"].items()}} for x in sorted(mult)]
        with LOCK:
            if any(v["state"] in ("queued","running") for v in JOBS.values()):return jsonify(error="A stress run is already active."),409
            jid=uid();JOBS[jid]={"jobId":jid,"state":"queued","done":0,"total":len(scenarios)+1,"step":"Waiting for pricing engine","cancel":False}
            for k in list(JOBS)[:-30]:JOBS.pop(k,None)
        def update(**kw):
            with LOCK:JOBS[jid].update(kw)
        def cancelled():
            with LOCK:return JOBS[jid]["cancel"]
        def worker():
            rows=[];base={};replay={};errors=[];finish="complete"
            try:
                with app.app_context(),run_lock:
                    update(state="running",step="Replaying snapshot baseline")
                    portfolio=portfolio_xml(a);currency=a["currency"];engine=a["engine"]
                    edits=current_edits_from_market(market) if engine=="ORE" else {}
                    br,bv=get_values(portfolio,a["trades"],currency,edits,runner,"STRESS_BASE_REPLAY",a["valuationDate"] if engine=="ORE" else DATE)
                    base={t["tradeId"]:bv.get(t["tradeId"],{}).get("npvBase") for t in a["trades"]}
                    replay={i:(v-a["values"][i]["npvBase"] if finite(v) is not None and finite(a["values"].get(i,{}).get("npvBase")) is not None else None) for i,v in base.items()}
                    if not any(finite(v) is not None for v in base.values()):raise ValueError("Baseline replay returned no usable marks.")
                    update(done=1)
                    for n,scenario in enumerate(scenarios,1):
                        if cancelled():finish="cancelled";break
                        update(step=f"Repricing {scenario['name']} ({n}/{len(scenarios)})")
                        try:
                            shocks=validate_shocks(scenario["shocks"],engine)
                            if engine=="ORE":
                                se,coverage=ore_shocked(edits,shocks,a["valuationDate"]);r,v=get_values(portfolio,a["trades"],currency,se,runner,"STRESS_"+str(n),a["valuationDate"])
                                marks={i:x.get("npvBase") for i,x in v.items()};runId=r["runId"];diagnostics=[]
                            else:
                                marks={};coverage={k:len(portfolio) for k in shocks};diagnostics=[];runId=[]
                                for t in portfolio:
                                    try:
                                        r=price_trade(fcn_shock(t,shocks),currency,risk_scenario=True);marks[t.get("id")]=r["reports"]["npv.csv"][0]["NPV(Base)"];runId.append(r["runId"])
                                    except Exception as e:diagnostics.append({"tradeId":t.get("id"),"error":str(e)[:350]})
                            row=results_for(a["trades"],base,marks,scenario,budget);row.update(quoteCoverage=coverage,runId=runId,diagnostics=diagnostics)
                        except Exception as e:
                            row=results_for(a["trades"],base,{},scenario,budget);row.update(status="FAILED",diagnostics=[{"error":str(e)[:500]}])
                        rows.append(row);update(done=n+1)
            except Exception as e:finish="failed";errors.append(str(e)[:1000]);app.logger.exception("Stress run failed")
            summary={"id":jid,"created":stamp(),"captureId":a["id"],"valuationDate":a["valuationDate"],"currency":a["currency"],"scope":a["scope"],"engine":a["engine"],"state":finish,"scenarioCount":len(rows),"completeCount":sum(r["status"]=="COMPLETE" for r in rows)}
            result={"summary":summary,"baseMarks":base,"baselineReplayDifference":replay,"scenarios":rows,"scenarioDefinitions":scenarios,"lossBudget":budget,"reverse":reverse_summary(rows,budget) if reverse and rows else None,"errors":errors,"note":"Actual repricing of saved trade definitions and market snapshot. Illustrative or user-supplied historical shock vectors; not historical return estimation. PFE/margin not repriced; loss budgets are what-if only, never recorded as actual breaches."}
            try:
                with db() as c:schema(c);c.execute("INSERT INTO stress_runs VALUES (?,?,?)",(jid,summary["created"],packed(result)));append_audit(c,"ENTERPRISE_STRESS_RUN",summary)
                sync_archive(app)
                update(state=finish,step="Saved "+finish,runId=jid)
            except Exception as e:update(state="failed",step="Save failed",error=str(e))
        threading.Thread(target=worker,daemon=True).start();return jsonify(JOBS[jid]),202
    @bp.get("/api/stress/job/<jid>")
    @handle
    def status(jid):
        with LOCK:
            if jid not in JOBS:raise ValueError("Job not active (check saved runs).")
            return jsonify(dict(JOBS[jid]))
    @bp.post("/api/stress/job/<jid>/cancel")
    @handle
    def cancel(jid):
        with LOCK:
            if jid not in JOBS or JOBS[jid]["state"] not in ("running","queued"):raise ValueError("Job not active.")
            JOBS[jid]["cancel"]=True;return jsonify(dict(JOBS[jid]))
    @bp.get("/api/stress/run/<rid>")
    @handle
    def saved(rid):
        with db() as c:
            schema(c);r=c.execute("SELECT record FROM stress_runs WHERE id=?",(rid,)).fetchone()
            if not r:raise ValueError("Stress report not found.")
            return jsonify(unpack(r[0]))
    app.register_blueprint(bp)
