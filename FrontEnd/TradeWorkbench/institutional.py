"""MM v2 institutional workspace, local role controls, evidence, batch and risk assistant."""
from __future__ import annotations
import os,json,math,threading,secrets,hmac,time,re,sqlite3
from datetime import timedelta
from pathlib import Path
from flask import Blueprint,request,jsonify,render_template,session,redirect,url_for,g
from archive_store import sync_archive
from control_core import *
from access_core import *
from risk_control import text_field,portfolio_xml,get_values
from market_governance import replay_guard,current_edits_from_market
from capital_core import saccr,frtb,bacva
from governance_core import reconcile
bp=Blueprint("institution",__name__);JOBS={};LOCK=threading.Lock()
def schema(c):
    c.executescript("""CREATE TABLE IF NOT EXISTS institution_records(id TEXT PRIMARY KEY,created TEXT NOT NULL,kind TEXT NOT NULL,payload BLOB NOT NULL);
    CREATE TABLE IF NOT EXISTS mm_users(username TEXT PRIMARY KEY,password_hash TEXT NOT NULL,role TEXT NOT NULL,enabled INTEGER NOT NULL);""")
def save(c,kind,data):
    r={"id":uid(),"created":stamp(),"kind":kind,**data}
    c.execute("INSERT INTO institution_records VALUES (?,?,?,?)",(r["id"],r["created"],kind,packed(r)));append_audit(c,"INSTITUTION_"+kind,{"id":r["id"],"actor":data.get("actor")})
    return r
def records(c,kind=None):
    rows=c.execute("SELECT payload FROM institution_records "+("WHERE kind=? " if kind else "")+"ORDER BY created DESC LIMIT 200",(kind,) if kind else ())
    return [unpack(r[0]) for r in rows]
def table_exists(c,name):
    return c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",(name,)).fetchone() is not None
def matching_reports(c,capture):
    cid=capture["id"];out={"stress":[],"ccr":[],"pnl":[],"capital":[],"batch":[]}
    for name,table,column in (("stress","stress_runs","record"),("ccr","ccr_runs","record"),("pnl","pnl_runs","record")):
        if not table_exists(c,table):continue
        for r in c.execute(f"SELECT * FROM {table} ORDER BY created DESC LIMIT 100"):
            if name=="ccr":
                from counterparty_risk import decode_ccr_run
                x=decode_ccr_run(c,r)
            else:x=unpack(r[column])
            summary=x.get("summary",x);matches=(summary.get("captureId")==cid or (name=="pnl" and x.get("closingId")==cid))
            if matches:
                out[name].append({k:summary.get(k) for k in ("id","kind","created","state","scope","currency","valuationDate","asOf","scenarioCount","completeCount")}|{"summaryMetrics":({ "worstLoss":max([v["loss"] for v in x.get("scenarios",[]) if v.get("loss") is not None],default=None),"reverse":x.get("reverse")} if name=="stress" else {"markChange":x.get("markChange"),"cashAdjustedPnl":x.get("cashAdjustedPnl")} if name=="pnl" else {"exposure":x.get("metricsSummary",{}).get("exposure"),"coverage":x.get("coverage"),"peakFundingGap":x.get("peakFundingGap")})})
    for r in records(c):
        if r.get("captureId")==cid and r["kind"]=="CAPITAL":out["capital"].append({"id":r["id"],"method":r["method"],"created":r["created"],"result":r["result"],"status":"Analytical / externally mapped"})
        if r["kind"]=="BATCH":
            for row in r.get("runs",[]):
                if row["captureId"]==cid:out["batch"].append({"id":r["id"],"created":r["created"],**row})
    return out
def summary_pack(c,a):
    m=measures(a);npv=strict([a["values"].get(t["tradeId"],{}).get("npvBase") for t in a["trades"]]);checks=evaluate(a,limit_list(c));matched=matching_reports(c,a)
    p={"captureId":a["id"],"valuationDate":a["valuationDate"],"currency":a["currency"],"scope":a["scope"],"engine":a["engine"],"runId":a["runId"],"marketId":a["marketId"],"revision":a["revision"],"created":a["created"],"provenance":a.get("provenance"),"trades":len(a["trades"]),"valued":sum(finite(a["values"].get(t["tradeId"],{}).get("npvBase")) is not None for t in a["trades"]),"netNpv":npv,"measures":m,"cube":cube(a,"portfolio"),"currentLimitDefinitionsApplied":checks,"matchingReports":matched,"diagnostics":a.get("diagnostics",[]),"note":"Saved snapshot only; no current book or live market inference. Current limit definitions are evaluated against the selected archived metrics; no official breach status change. Missing metrics/reports remain unavailable."}
    return p
def explain(pack,topic):
    c=pack["currency"];m=pack["measures"];fmt=lambda v:f"{v:,.2f} {c}" if v is not None else "unavailable"
    head=f"Snapshot {pack['captureId']} | {pack['valuationDate']} | {pack['scope'] or 'Whole book'} | {c} | {pack['engine']} | coverage {pack['valued']}/{pack['trades']}."
    if topic=="limits":
        rows=pack["currentLimitDefinitionsApplied"];attention=[r for r in rows if r["status"] in ("BREACH","WARNING","UNAVAILABLE")]
        lines=[f"{r['name']}: {r['status']}; measured {fmt(r['value'])}, limit {fmt(r['threshold'])}." for r in attention]
        return [head]+(lines or ["No warning, breach or unavailable result in the applicable limit definitions. If no definitions exist, no limits were checked."])
    if topic=="stress":
        refs=pack["matchingReports"]["stress"]
        lines=[f"Stress run {r['id']}: worst known loss {fmt(r['summaryMetrics']['worstLoss'])}; coverage {r['completeCount']}/{r['scenarioCount']} scenarios." for r in refs[:5]]
        return [head]+(lines or ["No matching enterprise stress report; default snapshot stress loss "+fmt(m.get("stressLoss"))+"."])
    if topic=="pnl":
        refs=pack["matchingReports"]["pnl"]
        lines=[f"P&L report {r['id']}: mark change {fmt(r['summaryMetrics']['markChange'])}; cash-adjusted {fmt(r['summaryMetrics']['cashAdjustedPnl'])}." for r in refs[:5] if r.get("kind")=="PNL"]
        return [head]+(lines or ["No matching P&L bridge. Capture/compare marks; do not infer actual daily P&L."])
    if topic=="credit":
        refs=pack["matchingReports"]["ccr"]
        return [head]+([f"CCR reports: {len(refs)}; latest {refs[0]['id']} ({refs[0]['kind']}). Review the linked set-level report; do not add standalone PFE."] if refs else ["No matching saved CCR report. Confirm legal netting/dated collateral and run the CCR workflow."])
    if topic=="coverage":return [head,f"Missing marks: {pack['trades']-pack['valued']}. Diagnostics: "+("; ".join(str(x)[:200] for x in pack["diagnostics"]) or "none recorded."),"No missing values are inferred as zero."]
    return [head,f"Net NPV {fmt(pack['netNpv'])}; gross notional {fmt(m.get('grossNotional'))}; VaR {fmt(m.get('var'))}; ES {fmt(m.get('es'))}.",
            f"Default stress loss {fmt(m.get('stressLoss'))}; matching enterprise stress reports {len(pack['matchingReports']['stress'])}; matched P&L reports {len(pack['matchingReports']['pnl'])}.",
            "Open the snapshot and linked reports to investigate. These are saved values, not live results."]

def register_institution_routes(app,runner,run_lock):
    app.config["MM_AUTH_REQUIRED"]=os.getenv("MM_AUTH_REQUIRED","0")=="1"
    app.secret_key=os.getenv("MM_SECRET_KEY") or secrets.token_hex(32)
    app.config.update(SESSION_COOKIE_HTTPONLY=True,SESSION_COOKIE_SAMESITE="Strict",SESSION_COOKIE_SECURE=os.getenv("MM_SECURE_COOKIE","0")=="1",PERMANENT_SESSION_LIFETIME=timedelta(hours=8))
    if app.config["MM_AUTH_REQUIRED"] and len(os.getenv("MM_SECRET_KEY",""))<32:raise RuntimeError("MM_AUTH_REQUIRED needs MM_SECRET_KEY (≥32 characters).")
    def db():return storage(app.config["CONTROL_DB"])
    if app.config["MM_AUTH_REQUIRED"]:
        with db() as c:
            schema(c)
            if c.execute("SELECT COUNT(*) FROM mm_users").fetchone()[0]==0:
                password=os.getenv("MM_ADMIN_PASSWORD")
                if not password:raise RuntimeError("Initial authenticated mode needs MM_ADMIN_PASSWORD (≥12 characters); remove it after bootstrap.")
                c.execute("INSERT INTO mm_users VALUES (?,?,?,1)",("admin",hash_password(password),"admin"))
    def token():
        if "csrf" not in session:session["csrf"]=secrets.token_hex(32)
        return session["csrf"]
    @app.context_processor
    def session_ui():return {"mm_auth":app.config["MM_AUTH_REQUIRED"],"mm_user":getattr(g,"mm_user",None),"mm_csrf":token() if app.config["MM_AUTH_REQUIRED"] else ""}
    @app.before_request
    def access():
        if not app.config["MM_AUTH_REQUIRED"]:return
        if request.endpoint in ("static","institution.login"):return
        name=session.get("user")
        with db() as c:
            schema(c);row=c.execute("SELECT username,role,enabled FROM mm_users WHERE username=?",(name,)).fetchone()
        if not row or not row["enabled"]:
            session.clear()
            if request.path.startswith("/api/"):return jsonify(error="Sign in required."),401
            return redirect(url_for("institution.login"))
        g.mm_user=dict(row)
        if request.endpoint=="institution.logout":
            if request.method=="POST" and hmac.compare_digest(request.form.get("csrf",""),token()):return
            return jsonify(error="Invalid CSRF token."),403
        if not allowed(row["role"],request.method,request.path):return jsonify(error="Role does not permit this action."),403
        if request.method not in ("GET","HEAD","OPTIONS"):
            if not hmac.compare_digest(request.headers.get("X-MM-CSRF",""),token()):return jsonify(error="Invalid CSRF token. Refresh and retry."),403
            payload=request.get_json(silent=True)
            # Existing reviewer/operator labels must match authenticated identity; browser pre-fills identity below.
            if isinstance(payload,dict):
                for label in ("actor","reviewer"):
                    if label in payload and payload[label]!=row["username"]:return jsonify(error="Operator/reviewer must equal signed-in username."),403
    @app.after_request
    def policies(response):
        response.headers["X-Content-Type-Options"]="nosniff"
        if request.endpoint!="static":response.headers["Cache-Control"]="no-store"
        response.headers["X-Frame-Options"]="DENY"
        if app.config["MM_AUTH_REQUIRED"] and getattr(g,"mm_user",None) and request.method not in ("GET","HEAD","OPTIONS") and request.endpoint not in ("institution.login","institution.logout"):
            try:
                with db() as c:append_audit(c,"AUTHENTICATED_ACTION",{"user":g.mm_user["username"],"role":g.mm_user["role"],"endpoint":request.endpoint,"status":response.status_code})
            except Exception:app.logger.exception("Authenticated action audit failed")
        return response
    @bp.route("/login",methods=["GET","POST"])
    def login():
        if not app.config["MM_AUTH_REQUIRED"]:return redirect(url_for("institution.page"))
        message=""
        if request.method=="POST":
            if not hmac.compare_digest(request.form.get("csrf",""),token()):message="Invalid session. Reload."
            elif session.get("retryAfter",0)>time.time():message="Wait before retrying."
            else:
                name=request.form.get("username","").strip().lower();pw=request.form.get("password","")
                with db() as c:
                    schema(c);u=c.execute("SELECT * FROM mm_users WHERE username=?",(name,)).fetchone()
                if u and u["enabled"] and verify_password(pw,u["password_hash"]):
                    session.clear();session["user"]=name;session.permanent=True;token()
                    with db() as c:append_audit(c,"AUTH_LOGIN",{"user":name})
                    return redirect(url_for("institution.page"))
                session["retryAfter"]=time.time()+3;message="Invalid credentials."
        return render_template("login.html",csrf=token(),message=message)
    @bp.post("/logout")
    def logout():session.clear();return redirect(url_for("institution.login"))
    def actor(p=None):
        return g.mm_user["username"] if getattr(g,"mm_user",None) else text_field((p or {}).get("actor") or "Local operator","operator")
    def handle(f):
        from functools import wraps
        @wraps(f)
        def wrapped(*a,**kw):
            try:return f(*a,**kw)
            except (ValueError,TypeError,KeyError,OverflowError) as e:return jsonify(error=str(e)),400
            except ImportError:return jsonify(error="ORE runtime unavailable."),503
            except Exception as e:app.logger.exception("Institutional workflow failed");return jsonify(error=str(e)),500
        return wrapped
    @bp.get("/institution")
    def page():return render_template("institution.html",active_page="institution")
    @bp.get("/capital")
    def capital_page():return render_template("capital.html",active_page="capital")
    @bp.get("/api/institution")
    @handle
    def overview():
        with db() as c:
            schema(c);captures=capture_list(c);runs=records(c);breaches=breach_list(c)
            return jsonify(captures=captures,records=[{k:r.get(k) for k in ("id","created","kind","captureId","method","actor","status","modelHash","name")} for r in runs],openBreaches=[r for r in breaches if r["state"]!="RESOLVED"],authRequired=app.config["MM_AUTH_REQUIRED"],user=getattr(g,"mm_user",None))
    @bp.get("/api/institution/pack/<cid>")
    @handle
    def pack(cid):
        with db() as c:schema(c);return jsonify(summary_pack(c,capture_read(c,cid)))
    @bp.post("/api/institution/assistant")
    @handle
    def assistant():
        p=request.get_json(silent=True) or {};topic=p.get("topic","overview")
        if topic not in ("overview","limits","stress","pnl","credit","coverage"):raise ValueError("Choose a supported investigation.")
        with db() as c:
            schema(c);a=summary_pack(c,capture_read(c,p["captureId"]))
            return jsonify(mode="Deterministic evidence assistant (no LLM or external data transfer)",answer=explain(a,topic),captureId=a["captureId"],runId=a["runId"],marketId=a["marketId"],references=a["matchingReports"],action="Inspect linked snapshot/report; no automatic approval or trade action.")
    @bp.post("/api/institution/capital")
    @handle
    def capital():
        p=request.get_json(silent=True) or {};method=p.get("method");fn={"SA_CCR":saccr,"FRTB":frtb,"BA_CVA":bacva}.get(method)
        if not fn:raise ValueError("Choose supported calculation kernel.")
        with db() as c:
            schema(c);a=capture_read(c,p["captureId"]);source=text_field(p.get("source"),"independent mapped inputs source",500)
            if method=="SA_CCR":text_field(p["inputs"].get("nettingSet"),"regulatory netting-set reference")
            result=fn(p["inputs"])
            r=save(c,"CAPITAL",{"captureId":a["id"],"asOf":a["valuationDate"],"currency":a["currency"],"method":method,"source":source,"actor":actor(p),"inputs":p["inputs"],"result":result,"status":"ANALYTICAL / NOT VALIDATED"})
            return jsonify(r),201
    @bp.post("/api/institution/validation")
    @handle
    def validation():
        p=request.get_json(silent=True) or {}
        with db() as c:
            schema(c);a=capture_read(c,p["captureId"]);tol=float(p["tolerance"]);rows=reconcile(a,p["csv"],tol)
            status="PASS FOR SUPPLIED MARK TEST ONLY" if rows and all(x["status"]=="PASS" for x in rows) else "EXCEPTIONS / INCOMPLETE"
            r=save(c,"MODEL_TEST",{"captureId":a["id"],"modelHash":a["provenance"]["hash"],"engine":a["engine"],"source":text_field(p["source"],"benchmark source"),"actor":actor(p),"tolerance":tol,"rows":rows,"status":status})
            return jsonify(r),201
    @bp.post("/api/institution/model-review")
    @handle
    def model_review():
        p=request.get_json(silent=True) or {};decision=p["decision"]
        if decision not in ("REVIEWED","REMEDIATION REQUIRED","RESTRICTED"):raise ValueError("Choose a review disposition (not production approval).")
        with db() as c:
            schema(c);a=capture_read(c,p["captureId"])
            evidence=next((r for r in records(c,"MODEL_TEST") if r["id"]==p.get("evidenceId") and r["captureId"]==a["id"]),None)
            if not evidence:raise ValueError("Select matching independent mark test evidence.")
            who=actor(p)
            if evidence["actor"].casefold()==who.casefold():raise ValueError("Reviewer must differ from evidence submitter.")
            return jsonify(save(c,"MODEL_REVIEW",{"captureId":a["id"],"modelHash":a["provenance"]["hash"],"evidenceId":evidence["id"],"actor":who,"status":decision,"name":text_field(p["note"],"review note",1500)})),201
    @bp.post("/api/institution/batch")
    @handle
    def batch():
        p=request.get_json(silent=True) or {};ids=p.get("captureIds",[])
        if not isinstance(ids,list) or not 1<=len(ids)<=12 or len(set(ids))!=len(ids):raise ValueError("Select 1–12 distinct snapshots.")
        who=actor(p);name=text_field(p.get("name") or "Valuation replay batch","batch name")
        with LOCK:
            if any(v["state"] in ("queued","running") for v in JOBS.values()):return jsonify(error="A batch is already in progress."),409
            jid=uid();JOBS[jid]={"id":jid,"state":"queued","done":0,"total":len(ids),"step":"Waiting for engine","cancel":False}
            for k in list(JOBS)[:-30]:JOBS.pop(k,None)
        def update(**kw):
            with LOCK:JOBS[jid].update(kw)
        def worker():
            rows=[];state="complete"
            with app.app_context():
                with run_lock:
                    update(state="running")
                    for idx,cid in enumerate(ids,1):
                        with LOCK:cancel=JOBS[jid]["cancel"]
                        if cancel:state="cancelled";break
                        update(step="Replaying "+cid[:10])
                        try:
                            with db() as c:schema(c);a=capture_read(c,cid);market=market_read(c,a["marketId"])
                            replay_guard(a);edits=current_edits_from_market(market) if a["engine"]=="ORE" else {}
                            r,v=get_values(portfolio_xml(a),a["trades"],a["currency"],edits,runner,"MM_BATCH_REPLAY",a["valuationDate"])
                            diff=[]
                            for t in a["trades"]:
                                i=t["tradeId"];old=finite(a["values"].get(i,{}).get("npvBase"));new=finite(v.get(i,{}).get("npvBase"));diff.append({"tradeId":i,"old":old,"new":new,"difference":new-old if old is not None and new is not None else None})
                            rows.append({"captureId":cid,"runId":r["runId"],"valuationDate":a["valuationDate"],"currency":a["currency"],"coverage":sum(x["difference"] is not None for x in diff),"tradeCount":len(diff),"totalDifference":strict([x["difference"] for x in diff]),"status":"COMPLETE" if all(x["difference"] is not None for x in diff) else "INCOMPLETE","trades":diff})
                        except Exception as exc:rows.append({"captureId":cid,"status":"FAILED","error":str(exc)[:500]})
                        update(done=idx)
                try:
                    with db() as c:schema(c);r=save(c,"BATCH",{"name":name,"actor":who,"status":"complete_with_exceptions" if state=="complete" and any(x["status"]!="COMPLETE" for x in rows) else state,"runs":rows,"note":"Same-input replay; never changes original marks or book. Failed items preserved."})
                    sync_archive(app)
                    update(state=state,step="Saved "+state,reportId=r["id"])
                except Exception as e:update(state="failed",step="Report save failed",error=str(e))
        threading.Thread(target=worker,daemon=True).start();return jsonify(JOBS[jid]),202
    @bp.get("/api/institution/job/<jid>")
    @handle
    def job(jid):
        with LOCK:
            if jid not in JOBS:raise ValueError("Batch not active; check saved reports.")
            return jsonify(dict(JOBS[jid]))
    @bp.post("/api/institution/job/<jid>/cancel")
    @handle
    def cancel(jid):
        with LOCK:
            if jid not in JOBS or JOBS[jid]["state"] not in ("queued","running"):raise ValueError("Batch not active.")
            JOBS[jid]["cancel"]=True;return jsonify(dict(JOBS[jid]))
    @bp.get("/api/institution/record/<rid>")
    @handle
    def record(rid):
        with db() as c:
            schema(c);r=c.execute("SELECT payload FROM institution_records WHERE id=?",(rid,)).fetchone()
            if not r:raise ValueError("Report not found.")
            return jsonify(unpack(r[0]))
    @bp.get("/api/institution/users")
    @handle
    def users():
        if not app.config["MM_AUTH_REQUIRED"]:raise ValueError("Enable authenticated mode first; current local mode has no role enforcement.")
        with db() as c:schema(c);return jsonify([dict(r) for r in c.execute("SELECT username,role,enabled FROM mm_users ORDER BY username")])
    @bp.post("/api/institution/users")
    @handle
    def add_user():
        if not app.config["MM_AUTH_REQUIRED"]:raise ValueError("Enable authenticated mode first.")
        p=request.get_json(silent=True) or {};name=p["username"].strip().lower();role=p["role"]
        if not re.fullmatch(r"[a-z0-9_.-]{3,64}",name) or role not in ROLES:raise ValueError("Invalid username/role.")
        ph=hash_password(p["password"])
        with db() as c:
            schema(c)
            if c.execute("SELECT 1 FROM mm_users WHERE username=?",(name,)).fetchone():raise ValueError("User exists.")
            c.execute("INSERT INTO mm_users VALUES (?,?,?,1)",(name,ph,role));append_audit(c,"USER_CREATED",{"username":name,"role":role,"admin":actor()})
        return jsonify(username=name,role=role,enabled=1),201
    @bp.patch("/api/institution/users/<name>")
    @handle
    def user_status(name):
        if not app.config["MM_AUTH_REQUIRED"]:raise ValueError("Enable authenticated mode first.")
        p=request.get_json(silent=True) or {};enabled=p.get("enabled")
        if not isinstance(enabled,bool) or name==actor():raise ValueError("Cannot disable own account; choose a boolean status.")
        with db() as c:
            schema(c);u=c.execute("SELECT role FROM mm_users WHERE username=?",(name,)).fetchone()
            if not u:raise ValueError("Unknown user.")
            c.execute("UPDATE mm_users SET enabled=? WHERE username=?",(int(enabled),name));append_audit(c,"USER_STATUS",{"username":name,"enabled":enabled,"admin":actor()})
        return jsonify(username=name,enabled=enabled)
    app.register_blueprint(bp)
