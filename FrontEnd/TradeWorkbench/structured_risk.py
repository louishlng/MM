"""FCN lifecycle evidence register and structured product risk center."""
from __future__ import annotations
import copy, json, math, xml.etree.ElementTree as ET
from datetime import date
from flask import Blueprint,request,jsonify,render_template
from control_core import *
from risk_control import load_book, build_portfolio, text_field, reporting, fcn_bump, provenance
from custom_fcn import TYPE,parse,price_trade
from lifecycle_core import lifecycle,confirmed_events
bp=Blueprint("structured",__name__)

def schema(c):
    c.executescript("""CREATE TABLE IF NOT EXISTS lifecycle_records(id TEXT PRIMARY KEY,trade_id TEXT NOT NULL,created TEXT NOT NULL,payload TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS structured_runs(id TEXT PRIMARY KEY,created TEXT NOT NULL,payload BLOB NOT NULL);""")
def version_records(c,tid):
    return [json.loads(r[0]) for r in c.execute("SELECT payload FROM lifecycle_records WHERE trade_id=? ORDER BY created",(tid,))]
def current_trade(app,tid):
    b,rows,_=load_book(app,"")
    t=next((x for x in rows if x["tradeId"]==tid and x["tradeType"]==TYPE),None)
    if not t:raise ValueError("Select a booked custom FCN.")
    xml=build_portfolio([t])[0];econ=copy.deepcopy(xml)
    econ.remove(econ.find("MarketAndModel"))
    for stock in econ.findall("./Underlyings/Stock"):
        for n in list(stock):
            if n.tag in ("Spot","VolatilityPercent","DividendYieldPercent"):stock.remove(n)
    return b,t,xml,digest(ET.tostring(econ,encoding="unicode"))
def view_trade(xml,rows,asof):
    x=copy.deepcopy(xml);m=x.find("MarketAndModel");m.find("ValuationDate").text=asof.isoformat()
    fixes=json.loads(m.findtext("HistoricalCloses","{}"));dis=set(json.loads(m.findtext("DisruptedDays","[]")))
    for r in rows:
        if r.get("action")=="FIXING" and r["date"]<=asof.isoformat():
            if r["disrupted"]:dis.add(r["date"]);fixes.pop(r["date"],None)
            else:fixes[r["date"]]=r["closes"];dis.discard(r["date"])
    m.find("HistoricalCloses").text=encode({k:v for k,v in fixes.items() if k<=asof.isoformat()})
    m.find("DisruptedDays").text=encode(sorted(k for k in dis if k<=asof.isoformat()))
    return x

def register_structured_routes(app,runner,run_lock):
    def db():return storage(app.config["CONTROL_DB"])
    def handle(f):
        from functools import wraps
        @wraps(f)
        def w(*a,**kw):
            try:return f(*a,**kw)
            except (ValueError,TypeError,KeyError,OverflowError) as e:return jsonify(error=str(e)),400
            except ImportError:return jsonify(error="ORE calendar bindings required."),503
            except Exception as e:app.logger.exception("Structured risk failed");return jsonify(error=str(e)),500
        return w
    @bp.get("/structured-risk")
    def page():return render_template("structured_risk.html",active_page="structured")
    @bp.get("/api/structured")
    @handle
    def overview():
        b,rows,_=load_book(app,"")
        with db() as c:
            schema(c);runs=[unpack(r[0])["summary"] for r in c.execute("SELECT payload FROM structured_runs ORDER BY created DESC LIMIT 100")]
        fcns=[t for t in rows if t["tradeType"]==TYPE]; concentration={}
        if fcns:
            for t in build_portfolio(fcns):
                n=float(t.findtext("./FCNTerms/Notes"))*float(t.findtext("./FCNTerms/NominalPerNote"))
                for stock in t.findall("./Underlyings/Stock"):
                    k=stock.findtext("Ticker");r=concentration.setdefault(k,{"ticker":k,"trades":0,"grossLinkedNominalHKD":0.})
                    r["trades"]+=1;r["grossLinkedNominalHKD"]+=n
        return jsonify(trades=[{k:t[k] for k in ("tradeId","portfolio","label","counterparty")} for t in fcns],runs=runs,revision=b["revision"],concentration=list(concentration.values()))
    def valuation_view(tid,asof):
        b,t,xml,h=current_trade(app,tid)
        with db() as c:schema(c);records=[r for r in version_records(c,tid) if r["economicsHash"]==h]
        x=view_trade(xml,records,asof);p=parse(x,lifecycle_review=True,risk_scenario=True)
        return b,t,x,h,records,p
    @bp.get("/api/structured/<tid>/lifecycle")
    @handle
    def review(tid):
        asof=date.fromisoformat(request.args["asOf"]);b,t,x,h,records,p=valuation_view(tid,asof)
        result=confirmed_events(lifecycle(p,asof),records)
        return jsonify(**result,tradeId=tid,revision=b["revision"],economicsHash=h,records=records,tickers=p["tickers"],marketAsOf=current_trade(app,tid)[2].findtext("./MarketAndModel/ValuationDate"),note="Closes and confirmations are user evidence, not exchange or custodian feeds. Historical review does not amend the trade.")
    @bp.post("/api/structured/<tid>/fixing")
    @handle
    def fixing(tid):
        p=request.get_json(silent=True) or {};d=date.fromisoformat(p["date"]);actor=text_field(p.get("actor"),"operator");source=text_field(p.get("source"),"fixing source")
        b,t,xml,h=current_trade(app,tid)
        with db() as c:
            schema(c);rows=[r for r in version_records(c,tid) if r["economicsHash"]==h]
            x=view_trade(xml,rows,d);parsed=parse(x,lifecycle_review=True,risk_scenario=True)
            valid_dates={day for day,*_ in parsed["events"]}
            # Previously disrupted observation can be corrected; expiry disruption requires amended terms.
            if d not in valid_dates and d not in parsed["disrupted"]:raise ValueError("Date is not a contractual call or expiry observation.")
            disrupted=p.get("disrupted") is True
            if disrupted and d==parsed["expiry"]:raise ValueError("Expiry disruption requires contractual date amendment; not supported.")
            closes=[] if disrupted else [float(v) for v in p.get("closes",[])]
            if not disrupted and (len(closes)!=3 or any(not math.isfinite(v) or v<=0 for v in closes)):raise ValueError("Provide three positive closes in displayed ticker order.")
            result={"id":uid(),"tradeId":tid,"economicsHash":h,"action":"FIXING","date":d.isoformat(),"created":stamp(),"actor":actor,"source":source,"disrupted":disrupted,"closes":closes,"bookRevision":b["revision"]}
            # append correction, never replace prior evidence
            trial=view_trade(xml,rows+[result],d);parse(trial,lifecycle_review=True,risk_scenario=True)
            c.execute("INSERT INTO lifecycle_records VALUES (?,?,?,?)",(result["id"],tid,result["created"],encode(result)));append_audit(c,"FCN_FIXING_RECORDED",result)
        return jsonify(result),201
    @bp.post("/api/structured/<tid>/confirm")
    @handle
    def confirm(tid):
        p=request.get_json(silent=True) or {};asof=date.fromisoformat(p["asOf"]);actor=text_field(p.get("actor"),"operator");source=text_field(p.get("source"),"custodian/payment evidence")
        b,t,x,h,records,parsed=valuation_view(tid,asof);r=confirmed_events(lifecycle(parsed,asof),records)
        event=next((e for e in r["cash"]+r["delivery"] if e["eventId"]==p.get("eventId")),None)
        if not event or event["status"]!="DUE / UNCONFIRMED":raise ValueError("Only due, unconfirmed obligations may be acknowledged.")
        record={"id":uid(),"tradeId":tid,"economicsHash":h,"action":"CONFIRMED","created":stamp(),"actor":actor,"source":source,"event":{k:v for k,v in event.items() if k!="status"}}
        with db() as c:schema(c);c.execute("INSERT INTO lifecycle_records VALUES (?,?,?,?)",(record["id"],tid,record["created"],encode(record)));append_audit(c,"FCN_SETTLEMENT_CONFIRMATION",record)
        return jsonify(record),201
    @bp.post("/api/structured/price")
    @handle
    def risk():
        p=request.get_json(silent=True) or {};tid=p["tradeId"];asof=date.fromisoformat(p["asOf"]);currency=reporting(p.get("currency","HKD"))
        b,t,x,h,records,parsed=valuation_view(tid,asof)
        if asof>parsed["expiry"]:raise ValueError("Post-expiry obligations belong in Lifecycle, not Monte Carlo valuation.")
        spots=p.get("spots")
        if spots is not None:
            if not isinstance(spots,list) or len(spots)!=3:raise ValueError("Provide three positive market spots.")
            for node,v in zip(x.findall("./Underlyings/Stock"),spots):
                if not math.isfinite(float(v)) or float(v)<=0:raise ValueError("Invalid spot.")
                node.find("Spot").text=str(v)
        elif asof.isoformat()!=t.get("valuationDate",current_trade(app,tid)[2].findtext("./MarketAndModel/ValuationDate")):raise ValueError("Supply actual as-of market spots for the selected date.")
        with run_lock:
            res=price_trade(x,currency);factors=[];stress=None
            if p.get("greeks"):
                portfolio=ET.Element("Portfolio");portfolio.append(x)
                _,s,factors=fcn_bump(portfolio,currency,True);stress=s[tid]
        run={"id":uid(),"created":stamp(),"tradeId":tid,"portfolio":t["portfolio"],"asOf":asof.isoformat(),"currency":currency,"revision":b["revision"],"economicsHash":h,"engine":res["engine"]}
        result={"summary":run,"reports":res["reports"],"runId":res["runId"],"factors":factors,"stressPnl":stress,"tradeXml":ET.tostring(x,encoding="unicode"),"provenance":provenance("FCN"),"note":"Model probabilities and expected cashflows are not lifecycle confirmations. Only dated, user-entered inputs. Flat GBM model; not calibrated."}
        with db() as c:schema(c);c.execute("INSERT INTO structured_runs VALUES (?,?,?)",(run["id"],run["created"],packed(result)));append_audit(c,"STRUCTURED_RISK_RUN",run)
        return jsonify(result),201
    @bp.post("/api/structured/surface")
    @handle
    def surface():
        p=request.get_json(silent=True) or {}
        with db() as c:
            schema(c);r=c.execute("SELECT payload FROM structured_runs WHERE id=?",(p["runId"],)).fetchone()
            if not r:raise ValueError("Select a saved FCN run.")
            saved=unpack(r[0])
        if saved["provenance"]["hash"]!=provenance("FCN")["hash"]:raise ValueError("Restore matching FCN model version before repricing.")
        x=ET.fromstring(saved["tradeXml"]);ccy=saved["summary"]["currency"];base=saved["reports"]["npv.csv"][0]["NPV(Base)"]
        grid=[]
        with run_lock:
            for spot in (-10,0,10):
                for vol in (-5,0,5):
                    y=copy.deepcopy(x)
                    for n in y.findall("./Underlyings/Stock"):
                        n.find("Spot").text=str(float(n.findtext("Spot"))*(1+spot/100))
                        n.find("VolatilityPercent").text=str(float(n.findtext("VolatilityPercent"))+vol)
                    try:
                        val=price_trade(y,ccy,risk_scenario=True)["reports"]["npv.csv"][0]["NPV(Base)"]
                        grid.append({"spotShockPct":spot,"volShockPoints":vol,"npv":val,"pnl":val-base,"status":"OK"})
                    except ValueError as exc:grid.append({"spotShockPct":spot,"volShockPoints":vol,"npv":None,"pnl":None,"status":str(exc)})
        return jsonify(currency=ccy,baseNpv=base,rows=grid,sourceRun=p["runId"],note="Parallel three-stock shocks, actual repricing with common random streams. Not a calibrated volatility surface.")
    @bp.get("/api/structured/run/<rid>")
    @handle
    def saved(rid):
        with db() as c:
            schema(c);r=c.execute("SELECT payload FROM structured_runs WHERE id=?",(rid,)).fetchone()
            if not r:raise ValueError("Run not found.")
            return jsonify(unpack(r[0]))
    app.register_blueprint(bp)
