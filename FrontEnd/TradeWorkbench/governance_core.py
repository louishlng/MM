"""MM 1.6 market data checks, independent marks, and P&L bridge helpers."""
from __future__ import annotations
from collections import Counter
import csv, io, math
from datetime import date
from control_core import finite, strict, compare_marks

def numeric(v):
    try:
        x=float(str(v).replace(",","").strip())
        return x if math.isfinite(x) and abs(x)<1e37 else None
    except (ValueError,TypeError):return None

def quote_unit(q):
    p=q.split("/");family=p[0];kind=p[1] if len(p)>1 else ""
    if family=="FXFWD":return "source forward points",1
    if family=="FX":return "FX rate",1
    if kind in ("BASIS_SPREAD","CREDIT_SPREAD","YIELD_SPREAD","RATE_NVOL"):return "bp",10000
    if kind=="RATE_LNVOL":return "vol pts" if family=="FX_OPTION" and p[-1].endswith(("RR","BF")) else "%",100
    if family=="BOND" and kind=="PRICE":return "% of par",100
    if kind=="RATE" and family not in ("CORRELATION","SEASONALITY"):return "%",100
    return "native",1

def quality(market,expected=None):
    rows=market["rows"];counts=Counter((r[0],r[1]) for r in rows)
    errors=[];families=Counter()
    for i,(d,q,v) in enumerate(rows):
        family=q.split("/")[0];families[family]+=1;x=numeric(v);p=q.split("/")
        reasons=[]
        if counts[(d,q)]>1:reasons.append("Duplicate date/identifier (review; source row kept)")
        if not q or not d:reasons.append("Missing identifier or date")
        try: date.fromisoformat(d)
        except ValueError:reasons.append("Invalid ISO quote date")
        if market.get("source","").startswith("ORE"):
            if x is None:reasons.append("Non-numeric / non-finite quote")
            elif len(p)>1 and ((family=="FX" and x<=0) or (p[1] in ("RATE_LNVOL","RATE_NVOL") and x<0 and not p[-1].endswith(("RR","BF")))):
                reasons.append("Non-positive FX rate or negative absolute volatility")
        if expected and d!=expected:reasons.append("Date differs from selected reference")
        if reasons:errors.append({"index":i,"date":d,"identifier":q,"value":v,"issues":reasons})
    return {"asOf":market.get("asOf"),"expectedDate":expected,"count":len(rows),"flagged":len(errors),"duplicateRows":sum(n for n in counts.values() if n>1),"families":dict(sorted(families.items())),"issues":errors}

def quote_comparison(a,b):
    aa={};bb={}
    for m,target in ((a,aa),(b,bb)):
        for d,q,v in m["rows"]:target.setdefault(q,[]).append((d,v))
    out=[]
    for q in sorted(aa.keys()|bb.keys()):
        av=aa.get(q,[]);bv=bb.get(q,[]);unit,scale=quote_unit(q)
        x=numeric(av[0][1]) if len(av)==1 else None;y=numeric(bv[0][1]) if len(bv)==1 else None
        state="AMBIGUOUS" if len(av)>1 or len(bv)>1 else "ADDED" if not av else "REMOVED" if not bv else "UNAVAILABLE" if x is None or y is None else "UNCHANGED" if x==y else "CHANGED"
        change=(y-x)*scale if state in ("CHANGED","UNCHANGED") else None
        out.append({"identifier":q,"family":q.split("/")[0],"opening":x*scale if x is not None else None,"closing":y*scale if y is not None else None,
                    "change":change,"unit":unit,"status":state})
    return out

def csv_records(text,required):
    if not isinstance(text,str) or not text.strip() or len(text)>4000000:raise ValueError("Paste a nonempty CSV (maximum 4 MB).")
    rd=csv.DictReader(io.StringIO(text.lstrip("\ufeff")));headers=set(rd.fieldnames or [])
    if not set(required)<=headers:raise ValueError("CSV columns required: "+", ".join(required))
    result=list(rd)
    if any(None in row or any(row.get(k) is None for k in required) for row in result):raise ValueError("CSV row has missing or extra columns.")
    if not result or len(result)>60000:raise ValueError("CSV must contain 1–60,000 observations.")
    return result

def ipv(market,text,tolerance):
    if not math.isfinite(tolerance) or tolerance<0:raise ValueError("Tolerance must be finite and non-negative (native quote unit).")
    exact={}
    for d,q,v in market["rows"]:exact.setdefault((d,q),[]).append(v)
    result=[];seen=set()
    for row in csv_records(text,("date","quote","independentValue")):
        key=(row["date"].strip(),row["quote"].strip())
        if key in seen:raise ValueError("Duplicate independent quote: "+key[1])
        seen.add(key);value=numeric(row["independentValue"])
        if value is None:raise ValueError("Invalid independent value: "+key[1])
        src=exact.get(key,[]);reference=numeric(src[0]) if len(src)==1 else None
        delta=reference-value if reference is not None else None
        bid=numeric(row.get("bid"));ask=numeric(row.get("ask"))
        if (bid is None)!=(ask is None) or (bid is not None and bid>ask):raise ValueError("Both bid and ask must be provided and ordered, or both omitted.")
        status="UNMATCHED" if not src else "AMBIGUOUS" if len(src)>1 else "UNAVAILABLE" if delta is None else "EXCEPTION" if abs(delta)>tolerance or (bid is not None and not bid<=reference<=ask) else "PASS"
        result.append({"date":key[0],"quote":key[1],"mmValue":reference,"independentValue":value,"bid":bid,"ask":ask,"difference":delta,"tolerance":tolerance,"status":status})
    return result

def reconcile(capture,text,tolerance):
    if not math.isfinite(tolerance) or tolerance<0:raise ValueError("Tolerance must be finite and non-negative.")
    known={r["tradeId"] for r in capture["trades"]};seen=set();out=[]
    for r in csv_records(text,("tradeId","date","currency","npv")):
        tid=r["tradeId"].strip()
        if tid in seen:raise ValueError("Duplicate independent mark: "+tid)
        seen.add(tid);x=numeric(r["npv"])
        if x is None:raise ValueError("Invalid independent NPV: "+tid)
        if r["date"].strip()!=capture["valuationDate"] or r["currency"].strip().upper()!=capture["currency"]:raise ValueError("Independent marks must match capture date and reporting currency.")
        mark=finite(capture["values"].get(tid,{}).get("npvBase"));delta=mark-x if mark is not None else None
        out.append({"tradeId":tid,"mmNpv":mark,"independentNpv":x,"difference":delta,"status":"UNMATCHED" if tid not in known else "UNAVAILABLE" if delta is None else "EXCEPTION" if abs(delta)>tolerance else "PASS"})
    for tid in sorted(known-seen):out.append({"tradeId":tid,"mmNpv":finite(capture["values"].get(tid,{}).get("npvBase")),"independentNpv":None,"difference":None,"status":"MISSING INDEPENDENT MARK"})
    return out

def adjusted_pnl(bridge,ledger,confirmed):
    if not confirmed or not ledger:return bridge
    rows=csv_records(ledger,("tradeId","amount"))
    expected={t["tradeId"] for t in bridge["rows"]};cash={}
    for r in rows:
        tid=r["tradeId"].strip();v=numeric(r["amount"])
        if tid in cash or tid not in expected or v is None:raise ValueError("Cash ledger must have one finite signed amount per compared trade.")
        cash[tid]=v
    if set(cash)!=expected:raise ValueError("Provide an explicit cash movement (including zero) for every trade in the bridge.")
    for r in bridge["rows"]:
        r["cashMovement"]=cash[r["tradeId"]];r["cashAdjustedPnl"]=r["markChange"]+r["cashMovement"] if r["markChange"] is not None else None
    bridge["cashAdjustedPnl"]=strict([r["cashAdjustedPnl"] for r in bridge["rows"]])
    bridge["cashLedgerSource"]="User-entered and asserted complete; signed receipts/payments in reporting currency. Not independently reconciled."
    return bridge

def quote_group(q):
    p=q.split("/");f=p[0];k=p[1] if len(p)>1 else ""
    if k in ("RATE_LNVOL","RATE_NVOL"):return "Volatility"
    if f.startswith("EQUITY"):return "Equity"
    if f in ("FX","FXFWD"):return "FX"
    if f.startswith("COMMODITY"):return "Commodity"
    if f.startswith(("CDS","INDEX_CDS","HAZARD","RECOVERY")) or k=="CREDIT_SPREAD":return "Credit"
    if f=="CORRELATION":return "Correlation"
    if "INFLATION" in f or f=="SEASONALITY":return "Inflation"
    if f.startswith("BOND"):return "Bond"
    if f in ("IR_SWAP","MM","FRA","IMM_FRA","ZERO","BASIS_SWAP","CC_BASIS_SWAP","BMA_SWAP","MM_FUTURE","OI_FUTURE"):return "Rates"
    return "Other"
