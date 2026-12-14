"""Scenario validation, full-revaluation result aggregation and discrete reverse stress."""
import math
from control_core import finite,strict
SHOCKS={"equity":("% relative spot",-95,200),"rates":("bp",-2000,2000),"credit":("bp",-2000,5000),"fx":("% USD strength",-90,200),"logvol":("vol pts",-50,100),"normalvol":("bp",-500,500),"commodity":("% relative price",-95,200),"correlation":("absolute correlation",-0.9,.9),"dividend":("bp",-2000,2000),"issuer":("bp",-2000,5000)}
SUPPORT={"ORE":set(SHOCKS)-{"dividend","issuer"},"FCN":{"equity","rates","credit","fx","logvol","correlation","dividend","issuer"}}
PRESETS=[
{"id":"equity_crash","name":"Equity sell-off / vol spike","category":"Hypothetical","source":"MM illustrative, not a historical calibration","shocks":{"equity":-20,"logvol":10}},
{"id":"rate_hike","name":"Rate hike / credit widening","category":"Hypothetical","source":"MM illustrative","shocks":{"rates":100,"credit":100}},
{"id":"usd_strength","name":"USD strength","category":"Hypothetical","source":"MM illustrative","shocks":{"fx":10}},
{"id":"cross_asset","name":"Cross-asset risk-off","category":"Hypothetical","source":"MM illustrative","shocks":{"equity":-15,"rates":50,"credit":75,"fx":5,"logvol":5}},
{"id":"commodity_crash","name":"Commodity sell-off","category":"Hypothetical","source":"MM illustrative","shocks":{"commodity":-25}},
{"id":"corr_increase","name":"Correlation breakdown / increase","category":"Hypothetical","source":"MM illustrative; invalid PSD scenarios unavailable","shocks":{"correlation":.10}}
]
def validate_shocks(raw,engine=None):
    if not isinstance(raw,dict) or not raw:raise ValueError("Enter at least one shock.")
    result={}
    for k,v in raw.items():
        if k not in SHOCKS:raise ValueError("Unknown factor: "+str(k))
        if isinstance(v,bool):raise ValueError("Numeric shock required.")
        x=float(v);_,lo,hi=SHOCKS[k]
        if not math.isfinite(x) or not lo<=x<=hi:raise ValueError(f"{k}: shock outside [{lo}, {hi}] {SHOCKS[k][0]}.")
        if x:
            if engine and k not in SUPPORT[engine]:raise ValueError(f"{k} unsupported for {engine}; scenario not evaluated.")
            result[k]=x
    if not result:raise ValueError("At least one nonzero shock is required.")
    if engine=="FCN" and "credit" in result and "issuer" in result:raise ValueError("FCN credit and issuer shocks refer to the same discount spread; choose one.")
    return result
def results_for(trades,base,shocked,scenario,loss_budget=None):
    rows=[]
    for t in trades:
        tid=t["tradeId"];a=finite(base.get(tid));b=finite(shocked.get(tid))
        rows.append({"tradeId":tid,"portfolio":t.get("portfolio",""),"assetClass":t.get("assetClass",""),"baseNpv":a,"stressedNpv":b,"pnl":b-a if a is not None and b is not None else None})
    pn=strict([x["pnl"] for x in rows]); groups={}
    for t in rows:groups.setdefault(t["portfolio"],[]).append(t["pnl"])
    loss=max(0,-pn) if pn is not None else None
    return {"scenarioId":scenario["id"],"name":scenario["name"],"multiplier":scenario.get("multiplier",1),"shocks":scenario["shocks"],"status":"COMPLETE" if pn is not None else "INCOMPLETE","coverage":sum(r["pnl"] is not None for r in rows),"tradeCount":len(rows),"pnl":pn,"loss":loss,"lossBudget":loss_budget,"budgetStatus":"UNAVAILABLE" if loss is None or loss_budget is None else "BREACH" if loss>=loss_budget else "WITHIN","groups":[{"portfolio":k,"pnl":strict(v)} for k,v in sorted(groups.items())],"trades":rows}
def reverse_summary(rows,budget):
    ordered=sorted(rows,key=lambda x:x["multiplier"]);first=next((r for r in ordered if r.get("loss") is not None and r["loss"]>=budget),None)
    gaps=any(r.get("loss") is None and (not first or r["multiplier"]<first["multiplier"]) for r in ordered)
    return {"firstTestedCrossing":first["multiplier"] if first else None,"loss":first["loss"] if first else None,"earlierUnavailable":gaps,"status":"CROSSING WITH EARLIER GAPS" if first and gaps else "TESTED CROSSING" if first else "INCONCLUSIVE" if gaps else "NO CROSSING ON TESTED GRID","note":"Discrete severity scan; not a global minimum or monotonic root. Untested levels may breach."}
