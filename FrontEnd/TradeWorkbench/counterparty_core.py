"""Local CCR analytics; not SA-CCR, regulatory EPE or a legal enforceability determination."""
from __future__ import annotations
from collections import defaultdict
from datetime import date,timedelta
import math,csv,io
from control_core import finite,strict,digest
def number(v,lo=0,hi=1e30,name="value"):
    if isinstance(v,bool):raise ValueError("Numeric "+name+" required.")
    x=float(v)
    if not math.isfinite(x) or not lo<=x<=hi:raise ValueError(f"Invalid {name}: require {lo} to {hi}.")
    return x
def set_key(t):
    cp=t.get("counterparty") or "UNASSIGNED"
    # Unknown identities or absent netting identifiers must never net across trades.
    ns=t.get("nettingSet") or ""
    return digest([cp,ns,t["tradeId"] if cp=="UNASSIGNED" or not ns else None,"FCN" if t.get("tradeType")=="CustomAutocallableFCN" else "OTC"])[:20]
def netting_sets(capture):
    out={}
    for t in capture["trades"]:
        k=set_key(t);cp=t.get("counterparty") or "UNASSIGNED";ns=t.get("nettingSet") or ""
        r=out.setdefault(k,{"setKey":k,"counterparty":cp,"nettingSet":ns or "Unassigned / trade-only","identified":cp!="UNASSIGNED" and bool(ns),"noteOnly":t.get("tradeType")=="CustomAutocallableFCN","trades":[]})
        val=capture["values"].get(t["tradeId"],{})
        r["trades"].append({"tradeId":t["tradeId"],"portfolio":t.get("portfolio",""),"tradeType":t.get("tradeType",""),"npv":finite(val.get("npvBase"))})
    return list(out.values())
def effective_balance(lots,ccy,extra_haircut=0):
    received=posted=0.;gross_received=gross_posted=0.;ineligible=0.
    for lot in lots:
        amount=number(lot["amount"],name="collateral amount");fx=number(lot["fxToBase"],.00000001,1e8,"FX to reporting currency")
        if lot["currency"]==ccy and abs(fx-1)>1e-10:raise ValueError("Same-currency collateral FX must be 1.")
        haircut=number(lot.get("haircutPct",0),0,100,"haircut")/100
        gross=amount*fx
        value=gross*(1-min(1,haircut+extra_haircut/100)) if lot.get("eligible") is True else 0
        if not lot.get("eligible"):ineligible+=gross
        if lot["direction"]=="RECEIVED":received+=value;gross_received+=gross
        elif lot["direction"]=="POSTED":posted+=value;gross_posted+=gross
        else:raise ValueError("Collateral direction must be RECEIVED or POSTED.")
    return {"received":received,"posted":posted,"signed":received-posted,"grossReceived":gross_received,"grossPosted":gross_posted,"ineligible":ineligible}
def margin_target(mark,agreement):
    return max(mark-agreement["receiveThreshold"],0)-max(-mark-agreement["postThreshold"],0)
def current_exposure(groups,agreements,balances,parents,ccy):
    out=[]
    for g in groups:
        k=g["setKey"];a=agreements.get(k);balance=balances.get(k);marked=[t["npv"] for t in g["trades"]]
        net=strict(marked);gross_pos=strict(marked,lambda v:max(v,0));gross_neg=strict(marked,lambda v:max(-v,0))
        legal=bool(a and a.get("legalNetting") and g["identified"] and not g["noteOnly"])
        collateral_ok=bool(legal and a.get("csa") and balance is not None and balance["currency"]==ccy)
        bal=effective_balance(balance["lots"],ccy) if balance and balance["currency"]==ccy else None
        pre=max(net,0) if legal and net is not None else gross_pos
        negative=max(-net,0) if legal and net is not None else gross_neg
        # CSA declared but balance missing is unknown, never inferred zero.
        ce=max(net-bal["signed"],0) if collateral_ok and net is not None else (None if legal and a.get("csa") else pre)
        ene=max(-net+bal["signed"],0) if collateral_ok and net is not None else (None if legal and a.get("csa") else negative)
        call=None
        if collateral_ok and net is not None:
            movement=margin_target(net,a)-bal["signed"];call=movement if abs(movement)>=a["mta"] else 0.
        out.append({**g,"parent":parents.get(g["counterparty"],g["counterparty"]),"tradeCount":len(marked),"coverage":sum(v is not None for v in marked),"netMark":net,"grossPositive":gross_pos,"grossNegative":gross_neg,
                    "legalNetting":legal,"csa":bool(legal and a.get("csa")),"agreement":a,"collateral":bal,
                    "preCollateralExposure":pre,"currentExposure":ce,"negativeExposure":ene,"variationMarginCall":call,
                    "fundingOutflow":max(-call,0) if call is not None else None,"status":"NOTE MARK (NOT OTC CLOSEOUT)" if g["noteOnly"] else "INCOMPLETE MARKS" if net is None else "GROSS / NETTING NOT CONFIRMED" if not legal else "CSA BALANCE REQUIRED" if a.get("csa") and not collateral_ok else "NETTED / USER ATTESTED"})
    return out
def quantile(vals,q):
    if not vals:raise ValueError("No path values.")
    return sorted(vals)[max(0,math.ceil(q*len(vals))-1)]
def parse_paths(text,expected_ccy,asof,valid_sets):
    if not isinstance(text,str) or not text.strip() or len(text)>9000000:raise ValueError("Paste path CSV (maximum 9 MB).")
    rd=csv.DictReader(io.StringIO(text.lstrip("\ufeff")))
    required={"setKey","asOf","date","pathId","currency","npv"}
    if not required<=set(rd.fieldnames or []):raise ValueError("Path CSV requires setKey,asOf,date,pathId,currency,npv.")
    out=defaultdict(lambda:defaultdict(dict));n=0
    for row in rd:
        n+=1
        if n>100000:raise ValueError("Limit 100,000 path rows.")
        if None in row or any(row.get(k) is None for k in required):raise ValueError("Invalid path CSV row.")
        k=row["setKey"].strip();d=date.fromisoformat(row["date"]);p=row["pathId"].strip()
        if row["currency"].strip()!=expected_ccy or row["asOf"].strip()!=asof or d<=date.fromisoformat(asof):raise ValueError("Each path must match snapshot currency/as-of and have a future date.")
        if k not in valid_sets or not p or p in out[k][d]:raise ValueError("Unknown/ineligible set, blank path ID or duplicate set/date/path.")
        out[k][d][p]=number(row["npv"],-1e30,1e30,"path NPV")
    if not out:raise ValueError("No paths supplied.")
    for k,grid in out.items():
        ids=set(next(iter(grid.values())))
        if len(ids)<2 or any(set(x)!=ids for x in grid.values()):raise ValueError("Each set needs a complete rectangular grid with at least two paths.")
    return out
def profiles(path_sets,current,asof,q,margin_mode,stress,hazard,recovery,discount,joint=False):
    """Empirical path exposures on supplied netted marks, with optional lagged VM approximation.
    MPOR freezes the projected collateral updates before each evaluation horizon.
    All path marks and security collateral values use the selected reporting currency.
    """
    start=date.fromisoformat(asof);per_set={r["setKey"]:r for r in current};curves=[];paths_out={};negative_paths={}
    for k,grid in path_sets.items():
        row=per_set[k];a=row["agreement"];bal=row["collateral"]
        if not row["legalNetting"] or row["noteOnly"] or row["currentExposure"] is None:raise ValueError("Paths require confirmed netting and complete snapshot/CSA balance for "+k)
        if margin_mode=="lagged" and not row["csa"]:raise ValueError("Lagged VM requires a declared CSA.")
        days=sorted(grid);ids=sorted(grid[days[0]])
        if len(ids)<math.ceil(1/(1-q)):raise ValueError("Path count too low for requested confidence; at least "+str(math.ceil(1/(1-q)))+" required.")
        # Stress both mark and collateral; scenario-dependent haircut on original lots supplied through caller balance.
        c0=(row.get("stressedCollateral",row["collateral"]) or {}).get("signed",0.) if row["csa"] else 0.
        receive,post=row["agreement"].get("receiveThreshold",0),row["agreement"].get("postThreshold",0)
        pgrid={d:{} for d in days};ngrid={d:{} for d in days}
        for pid in ids:
            signed=c0;prev_call=start;events=[(start,signed)];target=signed
            for d in days:
                m=grid[d][pid];m=m+max(m,0)*stress["positiveMarkPct"]/100
                if margin_mode=="lagged" and (d-prev_call).days>=a["frequencyDays"]:
                    nxt=margin_target(m,a)
                    if abs(nxt-target)>=a["mta"]:
                        target=nxt;events.append((d+timedelta(days=a["settlementLagDays"]),target))
                    prev_call=d
                cutoff=d-timedelta(days=a["mporDays"]) if margin_mode=="lagged" else start
                collateral=next((v for when,v in reversed(events) if when<=cutoff),c0)
                e=m-collateral
                pgrid[d][pid]=max(e,0);ngrid[d][pid]=max(-e,0)
        paths_out[k]=pgrid;negative_paths[k]=ngrid
        ce=row["currentExposure"]
        curves.append(exposure_curve(k,row["counterparty"],pgrid,ngrid,start,ce,q,hazard*stress["hazardMultiplier"],recovery,discount))
    joint_curves=[]
    if joint and paths_out:
        first=next(iter(paths_out.values()))
        if any(set(g)!=set(first) or any(set(g[d])!=set(first[d]) for d in first) for g in paths_out.values()):raise ValueError("Joint aggregation requires identical horizon dates and common path IDs across sets.")
        group_sets=defaultdict(list)
        for k in paths_out:group_sets[per_set[k]["parent"]].append(k)
        for name,ks in group_sets.items():
            if set(ks)!={r["setKey"] for r in current if r["parent"]==name}:continue # no claim of complete group PFE if sets omitted
            # Sum positive residuals per path; never net across legal sets or sum standalone PFE.
            pg={d:{p:sum(paths_out[k][d][p] for k in ks) for p in first[d]} for d in first}
            ng={d:{p:sum(negative_paths[k][d][p] for k in ks) for p in first[d]} for d in first}
            joint_curves.append(exposure_curve("GROUP:"+name,name,pg,ng,start,sum(per_set[k]["currentExposure"] for k in ks),q,hazard*stress["hazardMultiplier"],recovery,discount))
    return {"sets":curves,"jointGroups":joint_curves,"confidence":q,"marginMode":margin_mode}
def exposure_curve(k,cp,pg,ng,start,current,q,hazard,recovery,discount):
    points=[];prior=start;prior_ee=current;area=0.;cva=0.
    for d in sorted(pg):
        pos=list(pg[d].values());neg=list(ng[d].values());ee=sum(pos)/len(pos);ene=sum(neg)/len(neg)
        t0=(prior-start).days/365;t1=(d-start).days/365
        mid=(prior_ee+ee)/2;area+=mid*(t1-t0)
        cva+=(1-recovery)*mid*(math.exp(-hazard*t0)-math.exp(-hazard*t1))*math.exp(-discount*(t0+t1)/2)
        points.append({"date":d.isoformat(),"EE":ee,"ENE":ene,"PFE":quantile(pos,q),"paths":len(pos)})
        prior=d;prior_ee=ee
    horizon=(prior-start).days/365
    return {"setKey":k,"counterparty":cp,"curve":points,"peakPfe":max(p["PFE"] for p in points),"timeWeightedEE":area/horizon if horizon else None,"illustrativeIndependentCVA":cva,"horizonYears":horizon}
def limit_checks(limits,current,profile=None):
    groups=defaultdict(list)
    for r in current:groups["GROUP:"+r["parent"]].append(r)
    by={r["setKey"]:r["currentExposure"] for r in current}
    by.update({k:strict([r["currentExposure"] for r in v]) for k,v in groups.items()})
    peaks={x["setKey"]:x["peakPfe"] for x in (profile or {}).get("sets",[])+(profile or {}).get("jointGroups",[])}
    out=[]
    for lim in limits:
        value=(by if lim["metric"]=="CURRENT" else peaks).get(lim["target"])
        threshold=lim["threshold"];util=value/threshold*100 if value is not None else None
        out.append({**lim,"value":value,"utilization":util,"status":"UNAVAILABLE" if util is None else "BREACH" if util>=100 else "WARNING" if util>=lim["warning"] else "NORMAL"})
    return out

def attach_report_header(data,header):
    """Keep report identity distinct from measurement summary."""
    return {**data,**({"metricsSummary":data["summary"]} if "summary" in data and "id" not in data["summary"] else {}),"summary":header}
