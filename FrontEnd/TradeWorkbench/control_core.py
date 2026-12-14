"""Deterministic risk-control calculations and SQLite persistence (no engine dependency)."""
from __future__ import annotations
import hashlib, json, math, sqlite3, uuid, zlib
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

METRICS = {
    "grossNotional": "Gross notional", "grossNpv": "Gross absolute NPV", "absNetNpv": "Absolute net NPV",
    "stressLoss": "Stress loss (defined scenario)", "absDelta": "Absolute equity +1% sensitivity",
    "absDv01": "Absolute rate +1bp sensitivity", "absVega": "Absolute lognormal +1 vol point sensitivity",
    "absCS01": "Absolute credit +1bp sensitivity", "absFX": "Absolute USD-strength +1% sensitivity",
    "var": "VaR (99%, 1 day, assumed independent factors)", "es": "ES (99%, 1 day, assumed independent factors)"
}
DIMENSIONS = {"portfolio":"Portfolio","assetClass":"Asset class","tradeType":"Instrument","counterparty":"Counterparty",
              "nettingSet":"Netting set","npvCurrency":"NPV currency","contractCurrencies":"Contract currencies","tradeId":"Trade ID"}
def stamp(): return datetime.now(timezone.utc).isoformat()
def uid(): return uuid.uuid4().hex
def encode(x): return json.dumps(x, ensure_ascii=False, sort_keys=True, separators=(",",":"),allow_nan=False)
def digest(x): return hashlib.sha256(encode(x).encode()).hexdigest()
def packed(x): return zlib.compress(encode(x).encode(),6)
def unpack(x): return json.loads(zlib.decompress(x))
def finite(x): return float(x) if isinstance(x,(int,float)) and not isinstance(x,bool) and math.isfinite(x) and abs(x)<1e37 else None
def strict(values, transform=lambda x:x):
    vals=[finite(x) for x in values]
    return sum(transform(x) for x in vals) if vals and all(x is not None for x in vals) else None
def absolute(x): return abs(x) if x is not None else None

@contextmanager
def storage(path):
    p=Path(path); p.parent.mkdir(parents=True,exist_ok=True)
    conn=sqlite3.connect(p,timeout=20);conn.row_factory=sqlite3.Row
    try:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.executescript("""
        CREATE TABLE IF NOT EXISTS market_data(id TEXT PRIMARY KEY, payload BLOB NOT NULL);
        CREATE TABLE IF NOT EXISTS captures(id TEXT PRIMARY KEY, created TEXT NOT NULL, summary TEXT NOT NULL, payload BLOB NOT NULL);
        CREATE TABLE IF NOT EXISTS limits(id TEXT PRIMARY KEY, definition TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS breaches(id TEXT PRIMARY KEY, limit_id TEXT NOT NULL, created TEXT NOT NULL, record TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS audit(id TEXT PRIMARY KEY, created TEXT NOT NULL, action TEXT NOT NULL, payload TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS market_captures(id TEXT PRIMARY KEY, created TEXT NOT NULL, record TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS overrides(id TEXT PRIMARY KEY, created TEXT NOT NULL, record TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS pnl_runs(id TEXT PRIMARY KEY, created TEXT NOT NULL, record BLOB NOT NULL);
        """)
        yield conn
        conn.commit()
    except Exception:
        conn.rollback();raise
    finally: conn.close()

def append_audit(conn, action, payload):
    conn.execute("INSERT INTO audit VALUES (?,?,?,?)",(uid(),stamp(),action,encode(payload)))

def market_store(conn, market):
    k=digest(market)
    conn.execute("INSERT OR IGNORE INTO market_data VALUES (?,?)",(k,packed(market)))
    return k

def market_read(conn,k):
    r=conn.execute("SELECT payload FROM market_data WHERE id=?",(k,)).fetchone()
    if r is None: raise ValueError("Market snapshot not found.")
    return unpack(r["payload"])

def capture_read(conn,k):
    r=conn.execute("SELECT payload FROM captures WHERE id=?",(k,)).fetchone()
    if r is None: raise ValueError("Valuation snapshot not found.")
    return unpack(r["payload"])

def capture_list(conn):
    return [json.loads(r["summary"]) for r in conn.execute("SELECT summary FROM captures ORDER BY created DESC LIMIT 300")]

def limit_list(conn):
    return [json.loads(x[0]) for x in conn.execute("SELECT definition FROM limits ORDER BY id")]

def breach_list(conn):
    return [json.loads(x[0]) for x in conn.execute("SELECT record FROM breaches ORDER BY created DESC LIMIT 1000")]

def capture_scope_rows(capture, scope):
    if capture["scope"] and scope!=capture["scope"]: return None
    if not scope and capture["scope"]: return None
    return [t for t in capture["trades"] if not scope or t["portfolio"]==scope]

def measures(capture, scope=None, rows=None):
    scope=capture["scope"] if scope is None else scope
    rs=capture_scope_rows(capture,scope) if rows is None else rows
    if rs is None or not rs: return {k:None for k in METRICS}
    v=capture["values"]; sensitivities=capture.get("sensitivities",{}); stressed=capture.get("stress",{})
    ids=[t["tradeId"] for t in rs]
    get=lambda key: [v.get(i,{}).get(key) for i in ids]
    m={"grossNotional":strict(get("notionalBase"),abs),"grossNpv":strict(get("npvBase"),abs),"absNetNpv":absolute(strict(get("npvBase")))}
    for name,key in {"absDelta":"delta","absDv01":"dv01","absVega":"vega","absCS01":"cs01","absFX":"fxa"}.items():
        m[name]=absolute(strict([sensitivities.get(i,{}).get(key) for i in ids]))
    stress=strict([stressed.get(i) for i in ids])
    m["stressLoss"]=max(0,-stress) if stress is not None else None
    # A VaR quantile is not additive; only report on the exact computed population.
    same=set(ids)=={x["tradeId"] for x in capture["trades"]}
    m["var"]=finite(capture.get("var",{}).get("var")) if same else None
    m["es"]=finite(capture.get("var",{}).get("es")) if same else None
    return m

def cube(capture, dim):
    if dim not in DIMENSIONS: raise ValueError("Unknown risk dimension.")
    groups={}
    for t in capture["trades"]:
        x=capture["values"].get(t["tradeId"],{})
        k=x.get("npvCurrency") if dim=="npvCurrency" else t.get(dim)
        if isinstance(k,list): k=", ".join(k)
        groups.setdefault(str(k or "Unassigned"),[]).append(t)
    out=[]
    for key,ts in sorted(groups.items()):
        vals=[capture["values"].get(t["tradeId"],{}) for t in ts]
        out.append({"group":key,"count":len(ts),"valued":sum(finite(v.get("npvBase")) is not None for v in vals),
                    "npv":strict([v.get("npvBase") for v in vals]), **measures(capture,rows=ts)})
    return out

def evaluate(capture, definitions):
    out=[]
    for lim in definitions:
        if not lim.get("enabled",True) or lim["currency"]!=capture["currency"]:continue
        rows=capture_scope_rows(capture,lim["scope"])
        if rows is None: continue # scope is not in this calculation: no false zero or resolution
        value=measures(capture,lim["scope"]).get(lim["metric"])
        util=value/lim["threshold"]*100 if value is not None else None
        status="UNAVAILABLE" if util is None else "BREACH" if util>=100 else "WARNING" if util>=lim["warning"] else "NORMAL"
        out.append({"limitId":lim["id"],"name":lim["name"],"scope":lim["scope"],"metric":lim["metric"],"currency":lim["currency"],
                    "threshold":lim["threshold"],"warning":lim["warning"],"value":value,"utilization":util,"status":status})
    return out

def record_breaches(conn,capture,checks):
    for c in checks:
        prior=next((b for b in breach_list(conn) if b["limitId"]==c["limitId"] and b["state"]!="RESOLVED"),None)
        if c["status"]=="UNAVAILABLE":continue
        if prior and prior.get("lastValuationDate","")>capture["valuationDate"]:continue # archived dates cannot clear newer breaches
        if c["status"]=="BREACH":
            if prior:
                r={**prior,"lastSeen":stamp(),"lastCapture":capture["id"],"lastValue":c["value"],"lastValuationDate":capture["valuationDate"]}
                conn.execute("UPDATE breaches SET record=? WHERE id=?",(encode(r),r["id"]))
            else:
                r={**c,"id":uid(),"state":"OPEN","created":stamp(),"lastSeen":stamp(),"lastCapture":capture["id"],"lastValue":c["value"],"lastValuationDate":capture["valuationDate"],"notes":[]}
                conn.execute("INSERT INTO breaches VALUES (?,?,?,?)",(r["id"],r["limitId"],r["created"],encode(r)))
                append_audit(conn,"BREACH_OPENED",{"breachId":r["id"],"captureId":capture["id"]})
        elif prior:
            r={**prior,"state":"RESOLVED","resolvedAt":stamp(),"lastCapture":capture["id"],"lastValue":c["value"],"lastValuationDate":capture["valuationDate"]}
            conn.execute("UPDATE breaches SET record=? WHERE id=?",(encode(r),r["id"]))
            append_audit(conn,"BREACH_RESOLVED_BY_MEASUREMENT",{"breachId":r["id"],"captureId":capture["id"]})

def store_capture(conn,capture):
    m=measures(capture)
    summary={k:capture[k] for k in ("id","name","created","valuationDate","scope","currency","revision","engine","marketId")}
    summary.update(tradeCount=len(capture["trades"]),valuedCount=sum(finite(x.get("npvBase")) is not None for x in capture["values"].values()),
                   npv=strict([capture["values"].get(t["tradeId"],{}).get("npvBase") for t in capture["trades"]]),metrics=m)
    conn.execute("INSERT INTO captures VALUES (?,?,?,?)",(capture["id"],capture["created"],encode(summary),packed(capture)))
    checks=evaluate(capture,limit_list(conn))
    if capture.get("monitoring",True):record_breaches(conn,capture,checks)
    append_audit(conn,"VALUATION_SNAPSHOT_CREATED",{"captureId":capture["id"],"marketId":capture["marketId"],"revision":capture["revision"]})
    return summary

def compare_marks(a,b):
    """Inventory bridge, not official P&L (cashflow/trade settlement ledger excluded)."""
    if a["scope"]!=b["scope"] or a["currency"]!=b["currency"] or a["engine"]!=b["engine"]:
        raise ValueError("Snapshots must share scope, reporting currency and pricing engine.")
    if a["valuationDate"]>b["valuationDate"] or a["created"]>=b["created"]:
        raise ValueError("Select an earlier snapshot followed by a later snapshot.")
    aa={t["tradeId"]:t for t in a["trades"]};bb={t["tradeId"]:t for t in b["trades"]}
    out=[]
    for tid in sorted(aa.keys()|bb.keys()):
        old=finite(a["values"].get(tid,{}).get("npvBase")) if tid in aa else 0.
        new=finite(b["values"].get(tid,{}).get("npvBase")) if tid in bb else 0.
        category="NEW" if tid not in aa else "REMOVED" if tid not in bb else "AMENDED" if aa[tid].get("economicsHash")!=bb[tid].get("economicsHash") else "EXISTING"
        row=bb.get(tid) or aa[tid]
        out.append({"tradeId":tid,"portfolio":row["portfolio"],"tradeType":row["tradeType"],"category":category,"openingMark":old,"closingMark":new,"markChange":new-old if old is not None and new is not None else None})
    return {"openingId":a["id"],"closingId":b["id"],"currency":b["currency"],"scope":b["scope"],"valuationDate":b["valuationDate"],
            "comparisonType":"Same-as-of valuation comparison" if a["valuationDate"]==b["valuationDate"] else "Cross-date mark-to-market bridge",
            "openingMark":strict([x["openingMark"] for x in out]),"closingMark":strict([x["closingMark"] for x in out]),
            "markChange":strict([x["markChange"] for x in out]),"rows":out,
            "categories": [{"category":k,"change":strict([x["markChange"] for x in out if x["category"]==k])} for k in ("EXISTING","AMENDED","NEW","REMOVED") if any(x["category"]==k for x in out)],
            "officialPnl":None,"note":"Market value change only; paid coupons, settlements, premiums and realized cash movements are not available from an accounting ledger."}
