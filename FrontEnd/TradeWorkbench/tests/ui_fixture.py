"""Isolated UI fixture server. NOT MM production API; no writes outside memory.
Run with Python containing Jinja2, then use tests/usability_test.cjs.
"""
import sys,json,os,html,urllib.parse,mimetypes
from pathlib import Path
from http.server import ThreadingHTTPServer,BaseHTTPRequestHandler
from jinja2 import Environment,FileSystemLoader,select_autoescape
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from capital_core import saccr,frtb,bacva
from control_core import METRICS,DIMENSIONS
routes={"index":"/","trade_blotter":"/trade-blotter","market_data":"/market-data","portfolio_risk":"/portfolio-risk","advanced_risk":"/advanced-risk","control.page":"/risk-control","governance.market_page":"/market-governance","governance.pnl_page":"/pnl","structured.page":"/structured-risk","stress.page":"/stress-testing","ccr.page":"/counterparty-risk","institution.page":"/institution","institution.capital_page":"/capital","institution.logout":"/logout","static":"/static"}
pages={"/":("index","pricer"),"/trade-blotter":("blotter","blotter"),"/market-data":("market","market"),"/portfolio-risk":("portfolio_risk","risk"),"/advanced-risk":("advanced_risk","advanced"),"/risk-control":("risk_control","control"),"/market-governance":("market_governance","governance"),"/pnl":("pnl","pnl"),"/structured-risk":("structured_risk","structured"),"/stress-testing":("enterprise_stress","stress"),"/counterparty-risk":("counterparty_risk","ccr"),"/institution":("institution","institution"),"/capital":("capital","capital")}
def url_for(endpoint,**kw):
    if endpoint=="static":return "/static/"+kw["filename"]
    if endpoint=="market_data" and kw.get("asset"):return "/market-data/"+kw["asset"]
    return routes[endpoint]
env=Environment(loader=FileSystemLoader(ROOT/"templates"),autoescape=select_autoescape());env.globals["url_for"]=url_for
capture={"id":"fixture-01","name":"UI TEST ONLY","valuationDate":"2025-02-10","currency":"USD","scope":"FX_1","engine":"ORE","revision":1,"created":"2025-02-10T10:00:00Z","tradeCount":2,"valuedCount":2,"npv":10}
ms={k:None for k in METRICS};ms.update(grossNotional=100000,grossNpv=100,absNetNpv=10)
pack={"captureId":capture["id"],"valuationDate":capture["valuationDate"],"currency":"USD","scope":"FX_1","engine":"ORE","runId":"FIXTURE-NOT-ENGINE","marketId":"fixture-market","revision":1,"created":capture["created"],"provenance":{"bindingVersion":"fixture","hash":"fixture-hash"},"trades":2,"valued":2,"netNpv":10,"measures":ms,"cube":[{"group":"FX_1","count":2,"valued":2,"npv":10,**ms}],"currentLimitDefinitionsApplied":[],"matchingReports":{k:[] for k in ("stress","ccr","pnl","capital","batch")},"diagnostics":[],"note":"Synthetic UI-only fixture. No live calculation."}
records=[]
class Handler(BaseHTTPRequestHandler):
    def log_message(self,*a):pass
    def send(self,obj,status=200,typ="application/json"):
        data=json.dumps(obj).encode() if typ=="application/json" else obj.encode() if isinstance(obj,str) else obj
        self.send_response(status);self.send_header("Content-Type",typ);self.send_header("Content-Length",str(len(data)));self.end_headers();self.wfile.write(data)
    def do_GET(self):
        path=urllib.parse.urlsplit(self.path).path
        if path.startswith("/static/"):
            f=ROOT/"static"/path.rsplit("/",1)[1]
            if f.is_file():return self.send(f.read_bytes(),typ=mimetypes.guess_type(f.name)[0] or "application/octet-stream")
            return self.send(b"",404,"text/plain")
        if path in pages:
            name,active=pages[path];return self.send(env.get_template(name+".html").render(active_page=active,asset="all",config={"MM_GOVERNANCE":True},mm_auth=False,mm_user=None,mm_csrf=""),typ="text/html; charset=utf-8")
        if path.startswith("/market-data/"):return self.send(env.get_template("market.html").render(active_page="market",asset=path.split("/")[-1],config={},mm_auth=False,mm_user=None),typ="text/html; charset=utf-8")
        if path=="/api/institution":return self.send({"captures":[capture],"records":[{k:v for k,v in r.items() if k not in ("result","inputs")} for r in records],"openBreaches":[],"authRequired":False,"user":None})
        if path.startswith("/api/institution/pack/"):return self.send(pack)
        if path.startswith("/api/institution/record/"):return self.send(next((r for r in records if r["id"]==path.rsplit("/",1)[-1]),{}))
        if path=="/api/control":return self.send({"portfolios":["FX_1","EQ_FCN_1"],"revision":1,"bookCount":2,"captures":[capture],"limits":[],"breaches":[],"metricLabels":METRICS,"dimensions":DIMENSIONS,"audit":[]})
        if path.startswith("/api/control/capture/"):return self.send({"id":capture["id"],"engine":"ORE","valuationDate":capture["valuationDate"],"currency":"USD","scope":"FX_1","revision":1,"runId":"fixture","created":capture["created"],"measures":ms,"cube":pack["cube"],"limits":[],"trades":[],"factors":[],"diagnostics":[],"advancedReferences":[],"stressSpec":[]})
        if path=="/api/stress":return self.send({"scenarios":[{"id":"fixture-shock","name":"Fixture equity stress","category":"Hypothetical","source":"Fixture","shocks":{"equity":-20}}],"captures":[capture],"units":{"equity":["% relative spot",-95,200]},"support":{"ORE":["equity"],"FCN":["equity"]},"runs":[]})
        if path=="/api/ccr":return self.send({"captures":[capture],"runs":[],"register":[]})
        if path.startswith("/api/ccr/capture/"):return self.send({"capture":{"id":capture["id"],"asOf":capture["valuationDate"],"currency":"USD","engine":"ORE","scope":"FX_1"},"current":[],"groups":[],"nativeReferences":[],"summary":{"exposure":None,"grossPositive":None,"marginOutflowKnown":0,"marginCoverage":0,"markCoverage":0,"tradeCount":0},"balances":{},"limits":[],"note":"UI fixture; no legal agreements."})
        if path=="/api/structured":return self.send({"trades":[],"runs":[],"revision":1,"concentration":[]})
        if path=="/api/governance":return self.send({"markets":[],"captures":[capture],"runs":[],"overrides":[]})
        if path.startswith("/api/governance/pnl-periods/"):return self.send([{"period":"Prior date","change":None,"reason":"Fixture only"}])
        if path=="/api/blotter":
            return self.send(json.loads((ROOT/"sample_reports/portfolio_blotter.json").read_text()))
        if path=="/api/instruments":return self.send({"samples":[],"valuationDate":"2025-02-10"})
        if path=="/api/health":return self.send({"oreAvailable":False,"engine":"fixture","status":"fixture"})
        if path=="/api/product-market":return self.send({"rows":[],"families":{},"valuationDate":"2025-02-10","fixingCount":0})
        if path=="/api/product-fixings":return self.send({"rows":[],"valuationDate":"2025-02-10"})
        # UI smoke only for older screens; return an explicit unavailable state rather than pretend to compute.
        return self.send({"error":"Unavailable in isolated usability fixture."},503)
    def do_POST(self):
        path=self.path;p=json.loads(self.rfile.read(int(self.headers.get("Content-Length","0"))) or b"{}")
        if path=="/api/institution/capital":
            try:
                r={"id":"fixture-capital-"+str(len(records)+1),"kind":"CAPITAL","created":"2025-02-10T10:00:00Z","captureId":capture["id"],"source":p["source"],"actor":p["actor"],"method":p["method"],"asOf":capture["valuationDate"],"currency":"USD","status":"UI FIXTURE / ANALYTICAL","result":{"SA_CCR":saccr,"FRTB":frtb,"BA_CVA":bacva}[p["method"]](p["inputs"])}
                records.insert(0,r);return self.send(r,201)
            except Exception as e:return self.send({"error":str(e)},400)
        if path=="/api/institution/assistant":return self.send({"mode":"Isolated fixture","answer":["No live calculation. Fixture snapshot FX_1 USD 2025-02-10; coverage 2/2. Missing VaR unavailable."],"action":"Review saved evidence."})
        return self.send({"error":"ORE execution unavailable in isolated usability fixture."},503)
if __name__=="__main__":
    ThreadingHTTPServer(("127.0.0.1",int(os.getenv("MM_UI_TEST_PORT","8877"))),Handler).serve_forever()
