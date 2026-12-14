"""Deterministic FCN lifecycle from supplied closes, never inferred from forecast paths."""
from decimal import Decimal,ROUND_HALF_UP,ROUND_DOWN
from datetime import date
import math
def rounding(v,n=2):return float(Decimal(str(v)).quantize(Decimal(1).scaleb(-n),rounding=ROUND_HALF_UP))

def lifecycle(p,asof):
    """p: validated custom_fcn.parse calculation inputs. asof can extend to settlement."""
    initial=p["initial"];strike=[rounding(v*p["strike"],4) for v in initial];barrier=[rounding(v*p["call"],4) for v in initial]
    nominal=p["nominal"];notes=p["notes"];sign=1 if p["t"].findtext("Position")=="Long" else -1
    expire=p["expiry"];first=p["first"];fix=p["fix"];terminal=None;missing=None;obs=[];cash=[];delivery=[]
    def flow(j,kind,when,amount,ccy="HKD"):
        cash.append({"eventId":f"{j}:{kind}:{when.isoformat()}","period":j+1,"type":kind,"date":when.isoformat(),"currency":ccy,"amount":amount*notes*sign,"status":"DUE / UNCONFIRMED" if when<=asof else "SCHEDULED"})
    # Issuance is contractual, signed from the booked holder/issuer viewpoint.
    flow(-1,"Subscription",p["issue"],-rounding(nominal*p["issue_price"]))
    for d,j,n,N,pay in p["events"]:
        if terminal:
            state="CANCELLED AFTER TERMINATION"
        elif d>asof:
            state="PENDING" if missing is None else "BLOCKED BY MISSING FIXING"
        elif missing is not None:state="BLOCKED BY MISSING FIXING"
        elif d not in fix:
            missing=d;state="MISSING FIXING"
        else:
            s=fix[d];worst=min(range(3),key=lambda k:(rounding(s[k]/initial[k]*100,4),k))
            if d==expire:
                physical=s[worst]<strike[worst];state="EXPIRY PHYSICAL" if physical else "EXPIRY CASH"
                terminal={"kind":"PHYSICAL" if physical else "MATURITY","date":d,"period":j,"pay":pay,"worst":worst,"closes":s,"coupon":rounding(nominal*p["coupon"])}
            elif all(v>=b for v,b in zip(s,barrier)):
                state="AUTOCALLED";terminal={"kind":"AUTOCALLED","date":d,"period":j,"pay":pay,"worst":worst,"closes":s,"coupon":rounding(nominal*p["coupon"]*n/N)}
            else:state="NO CALL"
        obs.append({"date":d.isoformat(),"period":j+1,"status":state,"closes":fix.get(d),"worstPerformancePct":min(v/i*100 for v,i in zip(fix[d],initial)) if d in fix else None,"settlementCandidate":pay.isoformat()})
    # Prior complete coupon periods only; missing daily close blocks later coupon determinations.
    resolved_through=(terminal["date"] if terminal else missing if missing else asof)
    for j,(st,en,pay) in enumerate(p["periods"]):
        if terminal and j>=terminal["period"]:break
        if en<=asof and (missing is None or en<resolved_through):flow(j,"Fixed coupon",pay,rounding(nominal*p["coupon"]))
    if terminal:
        j=terminal["period"];pay=terminal["pay"];flow(j,"Final / accrued coupon",pay,terminal["coupon"])
        if terminal["kind"]=="PHYSICAL":
            k=terminal["worst"];q=Decimal(str(nominal))/Decimal(str(strike[k]))
            whole=int(q.to_integral_value(rounding=ROUND_DOWN));frac=rounding(q-whole,4)
            delivery.append({"eventId":f"{j}:Physical delivery:{pay.isoformat()}","period":j+1,"date":pay.isoformat(),"ticker":p["tickers"][k],"shares":whole*notes*sign,"status":"DUE / UNCONFIRMED" if pay<=asof else "SCHEDULED"})
            flow(j,"Fractional share cash",pay,rounding(frac*terminal["closes"][k]));flow(j,"Physical settlement expense",pay,-p["phys_exp"])
        else:flow(j,"Cash redemption",pay,nominal-p["cash_exp"])
    status="FIXINGS REQUIRED" if missing else terminal["kind"] if terminal else "LIVE" if asof>=p["issue"] else "PRE-ISSUE"
    return {"status":status,"asOf":asof.isoformat(),"missingFixing":missing.isoformat() if missing else None,
            "terminal":{**terminal,"date":terminal["date"].isoformat(),"pay":terminal["pay"].isoformat()} if terminal else None,
            "observations":obs,"cash":sorted(cash,key=lambda r:(r["date"],r["eventId"])),"delivery":delivery,
            "barriers":[{"ticker":k,"initial":i,"spot":s,"performancePct":100*s/i,"strike":st,"autocall":b,"toAutocallPct":100*(b/s-1),"toStrikePct":100*(st/s-1)} for k,i,s,st,b in zip(p["tickers"],initial,p["spots"],strike,barrier)]}

def confirmed_events(result,records):
    """Match confirmation to exact economics/fixing-derived cash/shares (not merely event ID)."""
    for row in result["cash"]+result["delivery"]:
        identity={k:v for k,v in row.items() if k!="status"}
        matches=[x for x in records if x.get("event")==identity and x.get("action")=="CONFIRMED"]
        if matches:row["status"]="CONFIRMED BY USER";row["confirmation"]=matches[-1]["created"]
    if result["terminal"] and all(r["status"]=="CONFIRMED BY USER" for r in result["cash"]+result["delivery"]):result["status"]="SETTLED (USER CONFIRMED)"
    return result
