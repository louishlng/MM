"""Custom worst-of no-knock-in daily autocall FCN, separate from OREApp.
ORE provides the Hong Kong calendar; correlated GBM and cash-flow analysis are
implemented in MM. All default market assumptions are illustrative, not quotes.
"""
from __future__ import annotations
from datetime import date, timedelta
from decimal import Decimal, ROUND_HALF_UP, ROUND_DOWN
import json
import math
import random
import time
import uuid
from functools import lru_cache

TYPE = "CustomAutocallableFCN"
SAMPLE = "Custom_Autocallable_FCN:0"

def rounded(v, places=2):
    return float(Decimal(str(v)).quantize(Decimal(1).scaleb(-places), rounding=ROUND_HALF_UP))

def num(node, tag, lo=None, hi=None):
    try:
        x = float(node.findtext(tag, ""))
    except (TypeError, ValueError):
        raise ValueError("Invalid " + tag) from None
    if not math.isfinite(x) or (lo is not None and x < lo) or (hi is not None and x > hi):
        raise ValueError("Invalid " + tag)
    return x

def day(node, tag):
    try:
        return date.fromisoformat(node.findtext(tag, ""))
    except (TypeError, ValueError):
        raise ValueError("Invalid date: " + tag) from None

@lru_cache(maxsize=8192)
def business(d):
    import ORE
    return ORE.HongKong().isBusinessDay(ORE.Date(d.day, d.month, d.year))

def advance(d, n):
    while n:
        d += timedelta(days=1)
        if business(d):
            n -= 1
    return d

def dates(start, end):
    d = start + timedelta(days=1)
    while d <= end:
        if business(d):
            yield d
        d += timedelta(days=1)

def parse(trade, risk_scenario=False, lifecycle_review=False):
    t, m = trade.find("FCNTerms"), trade.find("MarketAndModel")
    stocks = trade.findall("./Underlyings/Stock")
    if len(stocks) != 3 or t is None or m is None:
        raise ValueError("Three-stock HKD FCN terms are required.")
    if t.findtext("Currency") != "HKD" or t.findtext("Position") not in ("Long", "Short"):
        raise ValueError("This FCN supports HKD settlement and Long/Short position.")
    td, issue, first, expiry, settlement = [day(t,k) for k in ("TradeDate","IssueDate","FirstCallDate","ExpiryDate","SettlementDate")]
    asof = day(m,"ValuationDate")
    if not td <= issue < first < expiry <= settlement or not (td <= asof and (lifecycle_review or asof <= expiry)):
        raise ValueError("Require trade <= issue < first call < expiry <= settlement; valuation date from trade through expiry.")
    if not business(first) or not business(expiry) or not business(settlement):
        raise ValueError("First call, expiry and settlement must be Hong Kong business days.")
    if (expiry-td).days > 1095:
        raise ValueError("FCN supports up to three years.")
    notes = num(t,"Notes",1,1000000)
    if notes != int(notes):
        raise ValueError("Notes must be a whole number.")
    nominal = num(t,"NominalPerNote",1,1e9)
    strike = num(t,"ExercisePercent",.01,100)/100
    call = num(t,"AutocallPercent",.01,300)/100
    coupon = num(t,"CouponPercentPerPeriod",0,100)/100
    lag = num(t,"EarlySettlementBusinessDays",1,10)
    paths = num(m,"Paths",100,20000)
    seed = num(m,"Seed",0,2**32-1)
    if any(v != int(v) for v in (lag, paths, seed)):
        raise ValueError("Lag, paths and seed must be integers.")
    periods = []
    prev = issue
    for p in trade.findall("./ObservationSchedule/Period"):
        st,en,pay = (day(p,k) for k in ("Start","End","PayDate"))
        if st != prev or not st < en <= pay or not business(pay):
            raise ValueError("Periods must be contiguous, non-empty and paid on a Hong Kong business day.")
        periods.append((st,en,pay))
        prev=en
    if not periods or periods[-1][1:] != (expiry,settlement):
        raise ValueError("Final period must end on expiry and pay on settlement.")
    tickers = [s.findtext("Ticker","").strip() for s in stocks]
    if any(not s for s in tickers) or len(set(tickers)) != 3:
        raise ValueError("Enter three distinct tickers.")
    initial = [num(s,"InitialSpot",.0001,1e9) for s in stocks]
    spots = [num(s,"Spot",.0001,1e9) for s in stocks]
    vols = [num(s,"VolatilityPercent",0,300)/100 for s in stocks]
    divs = [num(s,"DividendYieldPercent",-20,100)/100 for s in stocks]
    if not risk_scenario and asof == td and any(abs(x-y)>1e-10 for x,y in zip(initial,spots)):
        raise ValueError("On trade date, valuation spots must equal the contractual initial closes.")
    a,b,c = (num(m,k,-.9999,.9999) for k in ("Correlation12","Correlation13","Correlation23"))
    l22=math.sqrt(1-a*a); l32=(c-a*b)/l22; residual=1-b*b-l32*l32
    if residual < -1e-12:
        raise ValueError("Correlation matrix is not positive semidefinite.")
    chol=(a,b,l22,l32,math.sqrt(max(0,residual)))
    r=num(m,"HKDInterestRatePercent",-20,100)/100
    credit=num(m,"IssuerDiscountSpreadBP",0,10000)/10000
    fx=num(m,"HKDPerUSD",.0001,1000)
    cash_exp=num(m,"CashSettlementExpensePerNote",0,nominal)
    phys_exp=num(m,"PhysicalSettlementExpensePerNote",0,nominal)
    issue_price=num(t,"IssuePricePercent",0,200)/100
    try:
        raw=json.loads(m.findtext("HistoricalCloses","{}")); raw_dis=json.loads(m.findtext("DisruptedDays","[]"))
        if not isinstance(raw,dict) or not isinstance(raw_dis,list): raise ValueError()
        disrupted={date.fromisoformat(x) for x in raw_dis}
        if any(d>asof or d<=issue or d>=expiry or not business(d) for d in disrupted): raise ValueError()
        fix={date.fromisoformat(k):[float(v) for v in values] for k,values in raw.items()}
        if any(len(v)!=3 or any(not math.isfinite(x) or x<=0 for x in v) for v in fix.values()): raise ValueError()
    except (ValueError,TypeError,AttributeError,OverflowError):
        raise ValueError("HistoricalCloses must be a JSON object of YYYY-MM-DD: [three positive closes]; DisruptedDays is a JSON list of past business dates (expiry disruption requires amended dates).") from None
    daily=[]; schedules=[]
    for j,(st,en,pay) in enumerate(periods):
        ds=[d for d in dates(st,en) if d not in disrupted]
        if not ds: raise ValueError("Observation period contains no scheduled trading days.")
        schedules.append((st,en,pay,len(ds)))
        for n,d in enumerate(ds,1):
            if first<=d<expiry: daily.append((d,j,n,len(ds),advance(d,int(lag))))
    events=daily+[(expiry,len(periods)-1,0,0,settlement)]
    if not lifecycle_review and any(d<=asof and d not in fix for d,*_ in events):
        missing=next(d for d,*_ in events if d<=asof and d not in fix)
        # An already called note does not require subsequent closes.
        if not any(d<=asof and d in fix and all(x>=rounded(y*call,4) for x,y in zip(fix[d],initial)) for d,*_ in daily if d<missing):
            raise ValueError("Missing historical close for "+missing.isoformat()+"; supply closing prices in ticker order.")
    return locals()

def price_trade(trade, currency="HKD", risk_scenario=False):
    start=time.perf_counter()
    p=parse(trade, risk_scenario=risk_scenario)
    if currency not in ("HKD","USD"):
        raise ValueError("Custom FCN reporting currency is HKD or USD (using entered HKD per USD).")
    asof=p["asof"]; total=p["notes"]*p["nominal"]; sign=1 if p["t"].findtext("Position")=="Long" else -1
    nominal=p["nominal"]; scales=p["notes"]*sign; fx=1 if currency=="HKD" else 1/p["fx"]
    paths=int(p["paths"]); periods=p["periods"]; expiry=p["expiry"]; settlement=p["settlement"]
    strike=[rounded(v*p["strike"],4) for v in p["initial"]]
    call=[rounded(v*p["call"],4) for v in p["initial"]]
    a,b,l22,l32,l33=p["chol"]; r=p["r"]; rate=r+p["credit"]
    def df(d): return math.exp(-rate*max((d-asof).days,0)/365)
    master_rng=random.Random(int(p["seed"]))
    eligible=p["events"]; future=[]; previous=asof
    for d,j,n,N,pay in eligible:
        if d>asof:
            dt=(d-previous).days/365
            future.append((d,j,n,N,pay,[(r-q-.5*v*v)*dt for q,v in zip(p["divs"],p["vols"])],[v*math.sqrt(dt) for v in p["vols"]]))
            previous=d
    fixed=[(d,j,n,N,pay) for d,j,n,N,pay in eligible if d<=asof]
    flow={}; terminal_counts=[0]*len(periods); calls=[0]*len(periods); loss=0; settle_stock=[0]*3
    total_pv=total_sq=0.0; coupon_sum=0.0; expected_days=0.; day_counts={}; delivery_qty=[0.]*3
    def add(bucket,j,kind,pay,amount):
        if pay>asof:
            key=(j,kind,pay); bucket[key]=bucket.get(key,0)+amount
    def maturity(bucket,s,j):
        worst=min(range(3),key=lambda k:(rounded(s[k]/p["initial"][k]*100,4),k))
        if s[worst]>=strike[worst]:
            add(bucket,j,"Cash redemption",settlement,nominal-p["cash_exp"])
            return False,worst
        quantity=Decimal(str(nominal))/Decimal(str(strike[worst]))
        whole=int(quantity.to_integral_value(rounding=ROUND_DOWN))
        frac=rounded(quantity-whole,4)
        delivery_qty[worst]+=whole
        # Physical share delivery: conditional expected settlement value under GBM;
        # fractional cash is fixed at expiry and paid on settlement.
        stock=whole*s[worst]*math.exp((r-p["divs"][worst])*(settlement-expiry).days/365)
        add(bucket,j,"Physical shares (settlement value)",settlement,stock)
        add(bucket,j,"Fractional cash",settlement,rounded(frac*s[worst]))
        add(bucket,j,"Physical expense",settlement,-p["phys_exp"])
        return True,worst
    for _ in range(paths):
        rng=random.Random(master_rng.getrandbits(64))  # same stream per path even when another path calls early
        bucket={}; s=list(p["spots"]); called=False; terminal=len(periods)-1; terminal_day=expiry; accrued=rounded(nominal*p["coupon"]); redemption_pay=settlement
        # Historical event path before today. Subsequent fixings are unnecessary once called.
        for d,j,n,N,pay in fixed:
            if d not in p["fix"]: raise ValueError("Missing historical close for "+d.isoformat())
            historic=p["fix"][d]
            if d==expiry:
                physical,worst=maturity(bucket,historic,j);loss+=int(physical);settle_stock[worst]+=int(physical);break
            if all(v>=k for v,k in zip(historic,call)):
                called=True;terminal=j;terminal_day=d;redemption_pay=pay;accrued=rounded(nominal*p["coupon"]*n/N);break
        else:
            for d,j,n,N,pay,drift,vol in future:
                z1,z2,z3=rng.gauss(0,1),rng.gauss(0,1),rng.gauss(0,1)
                z=(z1,a*z1+l22*z2,b*z1+l32*z2+l33*z3)
                s=[x*math.exp(mu+sig*w) for x,mu,sig,w in zip(s,drift,vol,z)]
                if d==expiry:
                    physical,worst=maturity(bucket,s,j);loss+=int(physical);settle_stock[worst]+=int(physical);break
                if all(v>=k for v,k in zip(s,call)):
                    called=True;terminal=j;terminal_day=d;redemption_pay=pay;accrued=rounded(nominal*p["coupon"]*n/N);break
        if called:
            calls[terminal]+=1;add(bucket,terminal,"Cash redemption",redemption_pay,nominal-p["cash_exp"])
        terminal_counts[terminal]+=1
        expected_days+=max(0,(redemption_pay-asof).days)
        day_counts[(terminal_day.isoformat(),"AUTOCALL" if called else "MATURITY")]=day_counts.get((terminal_day.isoformat(),"AUTOCALL" if called else "MATURITY"),0)+1
        for j,(_,_,pay) in enumerate(periods[:terminal]):
            add(bucket,j,"Fixed coupon",pay,rounded(nominal*p["coupon"]))
        add(bucket,terminal,"Fixed coupon",redemption_pay,accrued)
        val=sum(v*df(k[2]) for k,v in bucket.items())
        coupon_sum+=sum(v for k,v in bucket.items() if k[1]=="Fixed coupon")
        total_pv+=val;total_sq+=val*val
        for k,v in bucket.items():flow[k]=flow.get(k,0)+v
    pv=total_pv/paths*scales
    se=math.sqrt(max(0,(total_sq-total_pv*total_pv/paths)/(paths-1))/paths)*abs(scales)
    purchase=total*p["issue_price"]*df(p["issue"])*sign if asof<p["issue"] else 0
    tid=trade.get("id")
    report=[{"TradeId":tid,"TradeType":TYPE,"Maturity":settlement.isoformat(),"NPV":pv,"NpvCurrency":"HKD","NPV(Base)":pv*fx,"BaseCurrency":currency,"Notional":total,"NotionalCurrency":"HKD","Notional(Base)":total*fx,"NotePricePercent":pv/total*sign*100,"SubscriptionPV":purchase,"NetTradePV":pv-purchase,"MCStdError":se,"AutocallProbability":sum(calls)/paths,"PhysicalDeliveryProbability":loss/paths,"ExpectedDaysToRedemption":expected_days/paths}]
    cashflows=[{"TradeId":tid,"Period":k[0]+1,"PayDate":k[2].isoformat(),"Type":k[1],"Currency":"HKD","ExpectedAmount":v/paths*scales,"ExpectedPV":v/paths*scales*df(k[2])} for k,v in sorted(flow.items(),key=lambda kv:(kv[0][2],kv[0][0],kv[0][1]))]
    schedule=[{"Period":j+1,"StartDate":st.isoformat(),"EndDate":en.isoformat(),"ScheduledPayDate":pay.isoformat(),"TradingDays":N,"FullCouponPerNote":rounded(nominal*p["coupon"]),"AutocallProbability":calls[j]/paths,"TerminationProbability":terminal_counts[j]/paths} for j,(st,en,pay,N) in enumerate(p["schedules"])]
    daily=[{"Period":j+1,"CallDate":d.isoformat(),"ElapsedTradingDays":n,"PeriodTradingDays":N,"EarlySettlementDate":pay.isoformat(),"AccruedCouponPerNote":rounded(nominal*p["coupon"]*n/N)} for d,j,n,N,pay in p["daily"]]
    market=[{"Ticker":s,"InitialSpot":p["initial"][i],"Spot":p["spots"][i],"Strike":strike[i],"AutocallLevel":call[i],"VolatilityPercent":p["vols"][i]*100,"DividendYieldPercent":p["divs"][i]*100,"PhysicalDeliveryProbability":settle_stock[i]/paths,"ExpectedDeliveredShares":delivery_qty[i]/paths*scales} for i,s in enumerate(p["tickers"])]
    model=[{"Model":"Correlated GBM, daily closes; ORE Hong Kong calendar","Paths":paths,"Seed":int(p["seed"]),"HKDRatePercent":r*100,"IssuerSpreadBP":p["credit"]*10000,"Correlation12":a,"Correlation13":b,"Correlation23":num(p["m"],"Correlation23"),"MarketData":"Illustrative or user-entered; not calibrated","MCStdErrorHKD":se,"ExpectedCouponsHKD":coupon_sum/paths*scales}]
    return {"runId":uuid.uuid4().hex[:12],"tradeId":tid,"tradeType":TYPE,"valuationDate":asof.isoformat(),"reportingCurrency":currency,"elapsedMs":round((time.perf_counter()-start)*1000),"engine":"MM custom Monte Carlo (ORE calendar)","reports":{"npv.csv":report,"cashflow.csv":cashflows,"observation_schedule.csv":schedule,"daily_call_schedule.csv":daily,"underlying_market.csv":market,"model.csv":model,"redemption_distribution.csv":[{"TradeId":tid,"ObservationDate":d,"Kind":k,"Probability":n/paths} for (d,k),n in sorted(day_counts.items())]}}

def price_portfolio(portfolio,currency,npv_only=False):
    results=[price_trade(trade,currency) for trade in portfolio]
    if len({x["valuationDate"] for x in results})!=1:
        raise ValueError("FCNs in a portfolio must have the same valuation date.")
    result=dict(results[0]); result["elapsedMs"]=sum(v["elapsedMs"] for v in results); result["tradeId"]="FCN_PORTFOLIO"
    result["reports"]={name: [row for v in results for row in v["reports"][name]] for name in results[0]["reports"] if not npv_only or name=="npv.csv"}
    return result

