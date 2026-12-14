"""Bounded Basel calculation kernels, not validated jurisdictional regulatory reports.
CRE52 RC/PFE/EAD using independently mapped add-ons; MAR21 ordinary-bucket
delta/vega with independently supplied risk weights/correlations; MAR50.14
reduced BA-CVA aggregation of independently mapped standalone charges.
"""
import math
from collections import defaultdict
from counterparty_core import number
from governance_core import csv_records

def saccr(p):
    v=number(p["marketValue"],-1e30,1e30,"market value");c=number(p["collateral"],-1e30,1e30,"signed regulatory collateral")
    add=number(p["addon"],0,1e30,"supervisory aggregate add-on")
    margined=p.get("margined") is True
    if p.get("attested") is not True:raise ValueError("Attest the independently mapped scope, netting and haircut-adjusted regulatory inputs.")
    def calc(ad,rc):
        mult=1. if ad==0 else min(1.,.05+.95*math.exp(min(0.,(v-c)/(1.9*ad))))
        pfe=ad*mult
        return {"replacementCost":rc,"multiplier":mult if ad else None,"pfe":pfe,"ead":1.4*(rc+pfe),"aggregateAddon":ad}
    if margined:
        th=number(p["threshold"],0,1e30);mta=number(p["mta"],0,1e30);nica=number(p["nica"],-1e30,1e30)
        raw=calc(add,max(v-c,th+mta-nica,0))
        # Regulatory unmargined comparator may have a different eligible C; require independently mapped values.
        uncoll=number(p["unmarginedCollateral"],-1e30,1e30,"unmargined regulatory collateral")
        unadd=number(p["unmarginedAddon"],0,1e30,"unmargined supervisory add-on")
        um=1. if unadd==0 else min(1.,.05+.95*math.exp(min(0.,(v-uncoll)/(1.9*unadd))))
        cap=1.4*(max(v-uncoll,0)+um*unadd)
        return {**raw,"uncappedEad":raw["ead"],"unmarginedCap":cap,"ead":min(raw["ead"],cap),"capApplied":cap<raw["ead"],"scope":"Margined netting-set kernel; add-ons and collateral externally mapped"}
    return {**calc(add,max(v-c,0)),"scope":"Unmargined netting-set kernel; add-on and collateral externally mapped"}
def rho(r,scenario):
    if scenario=="HIGH":return min(1.,1.25*r)
    if scenario=="LOW":return max(2*r-1,.75*r)
    return r
def frtb(p):
    if p.get("attested") is not True:raise ValueError("Attest independent regulatory factor mapping, ordinary buckets only, and supplied prescribed inputs.")
    rows=csv_records(p["sensitivities"],("riskClass","measure","bucket","factor","sensitivity","riskWeight"))
    pairs=csv_records(p["correlations"],("riskClass","measure","level","left","right","correlation")) if str(p.get("correlations","")).strip() else []
    allowed={"GIRR","CSR_NONSEC","CSR_SEC_NONCTP","CSR_SEC_CTP","EQUITY","COMMODITY","FX"}
    weights={};buckets=defaultdict(dict)
    for r in rows:
        rc=r["riskClass"].strip();m=r["measure"].strip().upper();b=r["bucket"].strip();f=r["factor"].strip()
        if rc not in allowed or m not in ("DELTA","VEGA") or not b or not f:raise ValueError("Use supported risk class, DELTA/VEGA, ordinary bucket and factor.")
        k=(rc,m,b,f);w=number(r["riskWeight"],0,1e6,"risk weight");s=number(r["sensitivity"],-1e25,1e25,"mapped sensitivity")
        if k in weights and weights[k]!=w:raise ValueError("Conflicting risk weights on same factor.")
        weights[k]=w;buckets[(rc,m,b)][f]=buckets[(rc,m,b)].get(f,0)+s*w
    if len(weights)>2000 or any(len(factors)>250 for factors in buckets.values()):raise ValueError("Local kernel supports at most 2,000 mapped factors and 250 factors per ordinary bucket.")
    corr={}
    for r in pairs:
        rc=r["riskClass"].strip();m=r["measure"].strip().upper();level=r["level"].strip().upper();left=r["left"].strip();right=r["right"].strip()
        if rc not in allowed or m not in ("DELTA","VEGA") or level not in ("WITHIN","BETWEEN") or left==right:raise ValueError("Invalid correlation pair.")
        k=(rc,m,level,*sorted((left,right)))
        if k in corr:raise ValueError("Duplicate correlation pair.")
        corr[k]=number(r["correlation"],0,1,"prescribed ordinary-bucket correlation")
    # Explicit pair lookup: factor IDs must be qualified by their bucket (bucket/factor).
    def lookup(rc,m,l,a,b):
        k=(rc,m,l,*sorted((a,b)))
        if k not in corr:raise ValueError("Missing correlation: "+str(k))
        return corr[k]
    totals=[];detail=[]
    classes=sorted({(k[0],k[1]) for k in buckets})
    for scenario in ("LOW","MEDIUM","HIGH"):
        subtotal=0.
        for rc,m in classes:
            ks={};ss={}
            for (cl,me,b),factors in buckets.items():
                if (cl,me)!=(rc,m):continue
                vals=list(factors.items());q=sum(v*v for _,v in vals)
                for i,(f,v) in enumerate(vals):
                    for g,w in vals[i+1:]:q+=2*rho(lookup(rc,m,"WITHIN",b+"/"+f,b+"/"+g),scenario)*v*w
                ks[b]=math.sqrt(max(0,q));ss[b]=sum(v for _,v in vals)
                detail.append({"scenario":scenario,"riskClass":rc,"measure":m,"bucket":b,"bucketCharge":ks[b],"weightedNet":ss[b]})
            def sumq(s):
                q=sum(v*v for v in ks.values());keys=sorted(ks)
                for i,b in enumerate(keys):
                    for d in keys[i+1:]:q+=2*rho(lookup(rc,m,"BETWEEN",b,d),scenario)*s[b]*s[d]
                return q
            q=sumq(ss)
            if q<0:q=sumq({b:max(-ks[b],min(ks[b],v)) for b,v in ss.items()})
            charge=math.sqrt(max(0,q));subtotal+=charge
            detail.append({"scenario":scenario,"riskClass":rc,"measure":m,"bucket":"CLASS TOTAL","bucketCharge":charge,"weightedNet":None})
        totals.append({"scenario":scenario,"deltaVega":subtotal})
    external=p.get("external")
    total=None
    if isinstance(external,dict) and external.get("completeAttested") is True:
        curvature={s:number(external.get(s),0,1e30,"externally approved curvature") for s in ("LOW","MEDIUM","HIGH")}
        drc=number(external.get("drc"),0,1e30,"external DRC");rrao=number(external.get("rrao"),0,1e30,"external RRAO")
        for r in totals:r["curvatureExternal"]=curvature[r["scenario"]];r["sbmWithExternalCurvature"]=r["deltaVega"]+curvature[r["scenario"]]
        total=max(r["sbmWithExternalCurvature"] for r in totals)+drc+rrao
    return {"scenarioTotals":totals,"bucketDetails":detail,"deltaVegaMaximum":max(r["deltaVega"] for r in totals),"capitalWithExternalComponents":total,
            "scope":"Ordinary-bucket delta/vega aggregation only; independently mapped factors/RWs/correlations. Special/residual bucket rules, trade-level mapping, curvature, DRC and RRAO not calculated here."}
def bacva(p):
    if p.get("attested") is not True:raise ValueError("Attest external in-scope regulatory inputs and complete population.")
    if p.get("inputMode")=="netting":
        rows=csv_records(p["charges"],("counterparty","nettingSet","ead","effectiveMaturity","riskWeight","imm"))
        ids=set();groups={};details=[]
        for r in rows:
            cp=r["counterparty"].strip();ns=r["nettingSet"].strip()
            if not cp or not ns or (cp,ns) in ids:raise ValueError("Unique counterparty/netting set required.")
            ids.add((cp,ns));ead=number(r["ead"],0,1e30,"regulatory EAD");m=number(r["effectiveMaturity"],.00001,100,"effective maturity")
            rw=number(r["riskWeight"],0,1,"supervisory RW decimal");imm=r["imm"].strip().lower()
            if imm not in ("true","false"):raise ValueError("imm must be true or false.")
            df=1. if imm=="true" else -math.expm1(-.05*m)/(.05*m)
            contribution=rw/1.4*ead*m*df
            if cp in groups and groups[cp][0]!=rw:raise ValueError("Risk weight must be consistent across counterparty netting sets.")
            groups[cp]=(rw,groups.get(cp,(rw,0.))[1]+contribution)
            details.append({"counterparty":cp,"nettingSet":ns,"ead":ead,"effectiveMaturity":m,"riskWeight":rw,"DF":df,"scvaContribution":contribution})
        out=[{"counterparty":cp,"scva":v[1]} for cp,v in sorted(groups.items())]
    else:
        rows=csv_records(p["charges"],("counterparty","scva"));ids=set();out=[];details=[]
        for r in rows:
            cp=r["counterparty"].strip()
            if not cp or cp in ids:raise ValueError("One standalone charge per unique counterparty required.")
            ids.add(cp);out.append({"counterparty":cp,"scva":number(r["scva"],0,1e30,"SCVA")})
    vals=[r["scva"] for r in out];unscaled=math.sqrt((.5*sum(vals))**2+.75*sum(v*v for v in vals))
    return {"standalone":out,"nettingDetails":details,"reducedAggregationBeforeDiscount":unscaled,"discountScalar":.65,"reducedCapitalKernel":.65*unscaled,
            "scope":"MAR50.14–15 reduced BA-CVA analytical kernel with mapped SCVA or mapped EAD, effective maturity, RW and IMM status. No hedge recognition, regulatory scope/eligibility validation or jurisdictional certification."}
