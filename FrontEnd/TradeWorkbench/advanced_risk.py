"""Native ORE advanced analytics cases, isolated from MM's booked 2025 market."""
from __future__ import annotations

import csv
import copy
import io
import json
import math
import shutil
import tempfile
import threading
import uuid
import xml.etree.ElementTree as ET
from pathlib import Path
from statistics import NormalDist

from flask import Blueprint, jsonify, request
from archive_store import sync_archive

from blotter import build_portfolio, database, get_book, now, number, portfolio_name, revision, valuation_values
from portfolio_analytics import normalize_edits, signature
from product_samples import ROOT, DATE, INPUT, safe_json, run_portfolio, write_market

bp = Blueprint("advanced_risk", __name__)
LOCK = threading.Lock()
JOBS = {}
CASES = {
    "book_exposure": {"label": "Booked EUR/USD IR & FX exposure / PFE / XVA", "category": "Booked portfolio",
                   "date": DATE, "currency": "EUR", "description": "Native ORE uncollateralised simulation for EUR swaps/FRAs and EUR/USD FX forwards/options, with explicit constant LGM, FX volatility and credit assumptions."},
    "book_schedule": {"label": "Booked portfolio schedule IM", "category": "Booked portfolio",
                   "date": DATE, "currency": "USD", "description": "Native ORE schedule margin from freshly repriced book trades, using their reported USD NPV, notional and maturity. Rates, FX and equity supported; structured classification requires CRIF."},
    "parametric": {"label": "Parametric VaR", "category": "VaR", "source": "MarketRisk/Input/ore_parametricvar.xml",
                   "date": "2016-02-05", "currency": "EUR", "description": "ORE Delta-Gamma Normal VaR, supplied sensitivity report and covariance matrix; original example portfolio."},
    "historical": {"label": "Historical simulation VaR / ES", "category": "VaR", "source": "MarketRisk/Input/ore_histsimvar.xml",
                   "date": "2019-12-30", "currency": "EUR", "description": "ORE historical simulation, 10-day overlapping moves from supplied 2017–2019 market scenarios."},
    "exposure": {"label": "FX Monte Carlo exposure and PFE", "category": "Exposure", "source": "Exposure/Input/ore_fx.xml",
                   "date": "2016-02-05", "currency": "EUR", "description": "Native cross-asset simulation of example FX forwards/options, EPE, ENE, PFE and CVA."},
    "xva": {"label": "XVA and dynamic initial margin", "category": "XVA / Margin", "source": "InitialMargin/Input/Dim/ore_A0.xml",
                   "date": "2016-02-05", "currency": "EUR", "description": "Native ORE interest-rate simulation, CVA, DVA, FVA, MVA and dynamic initial margin with supplied credit/funding/CSA assumptions."},
    "simm": {"label": "ISDA SIMM 2.6 (10 day)", "category": "Margin", "source": "InitialMargin/Input/Simm/ore_SIMM2.6_10D.xml",
                   "date": "2020-12-28", "currency": "USD", "description": "Native ORE SIMM version 2.6 applied to supplied example CRIF, or uploaded compatible CRIF. Historical model version, not a current regulatory certification."},
    "schedule": {"label": "Initial margin schedule", "category": "Margin", "source": "InitialMargin/Input/Simm/ore_schedule.xml",
                   "date": "2020-12-28", "currency": "USD", "description": "Native ORE IM schedule calculation using supplied or uploaded compatible Schedule CRIF."},
}


def set_parameter(node, name, value):
    p = node.find(f"Parameter[@name='{name}']")
    if p is None:
        p = ET.SubElement(node, "Parameter", {"name": name})
    p.text = str(value)


def copy_files(source, destination):
    destination.mkdir(parents=True, exist_ok=True)
    for p in source.iterdir():
        if p.is_file():
            shutil.copy2(p, destination / p.name)


def prepare_case(case_id, directory, samples=256, quantile=.95, crif=None):
    case = CASES[case_id]
    examples = ROOT / "Examples"
    config_source = examples / case["source"]
    config = ET.parse(config_source)
    root = config.getroot()
    setup = root.find("Setup")
    source_input = config_source.parent
    # HistSimVar config lives in Input but its own inputPath points at Input/HistSimVar.
    if case_id == "historical":
        source_input = source_input / "HistSimVar"
    target_input = directory / "Examples" / source_input.relative_to(examples)
    copy_files(source_input, target_input)
    copy_files(examples / "Input", directory / "Examples" / "Input")
    if case_id == "parametric":
        shutil.copytree(source_input / "ParametricVar", target_input / "ParametricVar", dirs_exist_ok=True)
    out = directory / "Output"
    out.mkdir()
    set_parameter(setup, "inputPath", target_input.resolve())
    set_parameter(setup, "outputPath", out.resolve())
    set_parameter(setup, "continueOnError", "false")
    set_parameter(setup, "nThreads", "1")
    analytics = root.find("Analytics")
    for analytic in analytics:
        if analytic.get("type") in {"curves", "cashflow"}:
            set_parameter(analytic, "active", "N")
    if case_id in {"exposure", "xva"}:
        sim = analytics.find("Analytic[@type='simulation']")
        sim_file = target_input / sim.find("Parameter[@name='simulationConfigFile']").text
        sim_tree = ET.parse(sim_file)
        sim_tree.find("./Parameters/Samples").text = str(samples)
        sim_tree.write(sim_file, encoding="utf-8", xml_declaration=True)
        xva = analytics.find("Analytic[@type='xva']")
        set_parameter(xva, "quantile", quantile)
        # The reports are sufficient; avoid dumping very large readable scenario cubes.
        for analytic in (sim, xva):
            for p in list(analytic):
                if p.get("name") in {"rawCubeOutputFile", "netCubeOutputFile", "scenariodump"}:
                    analytic.remove(p)
    if crif is not None:
        if case_id not in {"simm", "schedule"}:
            raise ValueError("CRIF upload applies only to margin cases.")
        if not isinstance(crif, str) or len(crif.encode()) > 5_000_000:
            raise ValueError("CRIF must be UTF-8 CSV below 5 MB.")
        header = next(csv.reader(crif.lstrip("\ufeff").splitlines()), [])
        if not {"TradeID", "RiskType", "ProductClass", "Amount", "AmountCurrency"}.issubset(header):
            raise ValueError("CSV is missing required CRIF columns.")
        analytic = next(a for a in analytics if a.get("type") in {"simm", "imschedule"})
        (target_input / "mm_custom_crif.csv").write_text(crif, encoding="utf-8")
        set_parameter(analytic, "crif", "mm_custom_crif.csv")
    # Runner reads ore.xml; all input paths retain their original relative layout.
    config.write(target_input / "ore.xml", encoding="utf-8", xml_declaration=True)
    return target_input, out


def relevant(name):
    n = name.lower()
    return any(x in n for x in ("var", "expected_shortfall", "exposure", "xva", "simm", "margin", "schedule", "dim", "npv")) and not any(x in n for x in ("cube", "scenario", "regression", "calibration", "distribution"))


def clean_value(v):
    if isinstance(v, float) and (not math.isfinite(v) or abs(v) >= 1e37):
        return None
    return v


def clean_reports(reports):
    return {k: [{name: clean_value(v) for name, v in row.items()} for row in rows]
            for k, rows in reports.items()}


def mark_uncomputed_xva(reports, cva_only=False):
    disabled = {"FBA", "FCA", "FBAexOwnSP", "FCAexOwnSP", "FBAexAllSP", "FCAexAllSP",
                "COLVA", "MVA", "OurKVACCR", "TheirKVACCR", "OurKVACVA", "TheirKVACVA",
                "CollateralFloor", "AllocatedFBA", "AllocatedFCA"}
    if cva_only:
        disabled |= {"DVA", "AllocatedDVA"}
    for key, rows in reports.items():
        if key.lower() == "xva":
            for row in rows:
                for field in disabled.intersection(row):
                    row[field] = None


def csv_report(path):
    with path.open(encoding="utf-8-sig", errors="replace", newline="") as stream:
        reader = csv.DictReader(stream)
        if not reader.fieldnames:
            return []
        rows = []
        for row in reader:
            item = {}
            for k, v in row.items():
                if k is None:
                    continue
                k = k.lstrip("#")
                try:
                    value = float(v)
                    item[k] = clean_value(value)
                except (ValueError, TypeError):
                    item[k] = v
            rows.append(item)
            if len(rows) >= 10000:
                break
        return rows


def native_case(case_id, samples, quantile, crif, runner):
    import ORE
    case = CASES[case_id]
    with tempfile.TemporaryDirectory(prefix="mm-native-risk-", ignore_cleanup_errors=True) as temporary:
        input_dir, out = prepare_case(case_id, Path(temporary), samples, quantile, crif)
        result = runner(ORE, input_dir, {"tradeId": case_id}, case["date"])
        reports = {}
        for key, rows in result["reports"].items():
            if relevant(key) and isinstance(rows, list) and rows:
                reports[key] = [{k: clean_value(v) for k, v in row.items()} for row in rows[:10000]]
        for file in out.rglob("*.csv"):
            if relevant(file.stem) and file.stem not in reports:
                rows = csv_report(file)
                if rows:
                    reports[file.stem] = rows
        if not reports:
            raise RuntimeError("ORE completed but returned no relevant risk reports.")
        if case_id == "exposure":
            mark_uncomputed_xva(reports, cva_only=True)
        category = case["category"]
        if category == "VaR" and not any("var" in k.lower() for k in reports):
            raise RuntimeError("ORE did not return a VaR report.")
        if category in {"Exposure", "XVA / Margin"} and not any("exposure" in k.lower() for k in reports):
            raise RuntimeError("ORE did not return exposure profiles.")
        if category == "Margin" and not any(any(x in k.lower() for x in ("simm", "schedule", "margin")) for k in reports):
            raise RuntimeError("ORE did not return a margin report.")
        return safe_json({"case": case_id, **case, "runId": result["runId"], "completedAt": now(),
                          "samples": samples if case_id in {"exposure", "xva"} else None,
                          "quantile": quantile if case_id in {"exposure", "xva"} else None,
                          "input": "Uploaded CRIF" if crif is not None else "Original example inputs",
                          "reports": reports, "reportCounts": {k: len(v) for k, v in reports.items()}})


def factor_var(app, payload):
    """Delta-normal VaR/ES for the MM book using actual finite-difference sensitivities.

    Volatilities are explicit scenario assumptions, not estimated historical covariance.
    Equities and USD FX use percent-change units, IR/CDS use basis points.
    """
    scope = payload.get("portfolio", "")
    if scope:
        scope = portfolio_name(scope)
    currency = str(payload.get("currency", "USD")).upper()
    confidence = float(payload.get("confidence", .99))
    days = int(payload.get("days", 1))
    if confidence not in (.95, .975, .99) or not 1 <= days <= 250:
        raise ValueError("Choose 95%, 97.5% or 99% confidence and 1–250 days.")
    vol = payload.get("volatilities", {})
    keys = ("delta", "dv01", "cs01", "fxa", "vega", "normalVega")
    defaults = (1.5, 5, 5, .7, .5, 1)
    sigma = {}
    for key, default in zip(keys, defaults):
        v = float(vol.get(key, default))
        if not math.isfinite(v) or not 0 <= v <= 1000:
            raise ValueError("Each daily factor volatility must be finite and non-negative.")
        sigma[key] = v
    edits = normalize_edits(payload.get("marketEdits", {}))
    with database(app.config["BLOTTER_DB"]) as conn:
        book = get_book(conn)
        saved = conn.execute("SELECT value FROM metadata WHERE key='risk_overview'").fetchone()
        data = json.loads(saved[0]) if saved else None
        if data is None and book["revision"] == 1:
            file = Path(__file__).parent / "sample_reports" / "portfolio_risk_overview.json"
            if file.is_file():
                data = json.loads(file.read_text(encoding="utf-8"))
        if (not data or data["revision"] != book["revision"] or (data.get("portfolio") or "") != scope
                or data["baseCurrency"] != currency or data["marketSignature"] != signature(edits)):
            raise ValueError("First calculate book sensitivities for the same portfolio, reporting currency and market overrides.")
    trades = data["trades"]
    if not trades or any(number(t.get(k)) is None for t in trades for k in keys):
        raise ValueError("Complete finite-difference sensitivity results are required for every trade and factor.")
    z = NormalDist().inv_cdf(confidence)
    def aggregate(rows):
        exposures = {k: sum(t[k] for t in rows) for k in keys}
        sd = math.sqrt(sum((exposures[k] * sigma[k]) ** 2 for k in keys) * days)
        return {"npv": sum(t["baseNpv"] for t in rows), "sigma": sd, "var": z*sd,
                "es": math.exp(-z*z/2)/math.sqrt(2*math.pi)/(1-confidence)*sd,
                "exposures": exposures, "positions": len(rows)}
    groups = {}
    for row in trades:
        groups.setdefault(row["portfolio"], []).append(row)
    total = aggregate(trades)
    return {"case": "book_var", "label": "Booked portfolio factor VaR / ES", "date": DATE, "currency": currency,
            "portfolio": scope or None, "revision": book["revision"], "marketSignature": signature(edits),
            "model": "Delta-normal, independent zero-mean factor movements, square-root-of-time scaling",
            "confidence": confidence, "days": days, "volatilities": sigma, "total": total,
            "groups": [{"portfolio": name, **aggregate(rows)} for name, rows in sorted(groups.items())],
            "contributions": [{"factor": k, "sensitivity": total["exposures"][k], "dailyVolatility": sigma[k],
                               "varianceContribution": (total["exposures"][k]*sigma[k])**2*days} for k in keys],
            "input": "Actual ORE finite-difference sensitivities; user-assumed factor volatilities and zero correlations",
            "completedAt": now(), "runId": str(uuid.uuid4())}


def selected_book(app, payload):
    scope = portfolio_name(payload.get("portfolio"))
    edits = normalize_edits(payload.get("marketEdits", {}))
    with database(app.config["BLOTTER_DB"]) as conn:
        book = get_book(conn)
    trades = [t for t in book["trades"] if t["portfolio"] == scope]
    if not trades:
        raise ValueError("Select a booked portfolio with trades.")
    if any(t["tradeType"] == "CustomAutocallableFCN" for t in trades):
        raise ValueError("Advanced ORE portfolio analytics do not yet support the custom FCN engine.")
    return book, trades, scope, edits


def products_config(directory, portfolio, edits):
    input_dir = directory / "Input"
    output_dir = directory / "Output"
    copy_files(INPUT, input_dir)
    output_dir.mkdir()
    ET.ElementTree(portfolio).write(input_dir / "portfolio.xml", encoding="utf-8", xml_declaration=True)
    write_market(input_dir / "marketdata.csv", edits)
    config = ET.parse(input_dir / "ore.xml")
    setup = config.getroot().find("Setup")
    set_parameter(setup, "inputPath", input_dir.resolve())
    set_parameter(setup, "outputPath", output_dir.resolve())
    set_parameter(setup, "continueOnError", "false")
    set_parameter(setup, "nThreads", "1")
    config.getroot().remove(config.getroot().find("Analytics"))
    analytics = ET.SubElement(config.getroot(), "Analytics")
    return input_dir, output_dir, config, analytics


def add_analytic(analytics, kind, values):
    node = ET.SubElement(analytics, "Analytic", {"type": kind})
    set_parameter(node, "active", "Y")
    for name, value in values.items():
        set_parameter(node, name, value)
    return node


def book_schedule(app, payload, runner):
    import ORE
    book, trades, scope, edits = selected_book(app, payload)
    product_classes = {"rates": "Rates", "fx": "FX", "equity": "Equity"}
    if any(t["assetClass"] not in product_classes for t in trades):
        raise ValueError("Schedule classification is not established for structured products. Supply classified Schedule CRIF instead.")
    portfolio = build_portfolio(trades)
    valuation = run_portfolio(portfolio, "USD", edits, runner, scope, npv_only=True)
    vals = valuation_values(valuation, trades)
    stream = io.StringIO()
    writer = csv.writer(stream)
    writer.writerow(["TradeID","PortfolioID","ProductClass","RiskType","Qualifier","Bucket","Label1","Label2",
                     "AmountCurrency","Amount","AmountUSD","end_date","im_model"])
    from datetime import date
    for t in trades:
        v = vals.get(t["tradeId"], {})
        if number(v.get("npvBase")) is None or number(v.get("notionalBase")) is None or not v.get("maturity"):
            raise ValueError("Missing USD NPV, notional or maturity for " + t["tradeId"])
        maturity = date.fromisoformat(v["maturity"]).strftime("%d/%m/%Y")
        # Group by legal netting identifiers, not the administrative portfolio ID.
        netting = t["counterparty"] + "/" + (t["nettingSet"] or t["tradeId"])
        for kind, amount in (("PV", v["npvBase"]), ("Notional", abs(v["notionalBase"]))):
            writer.writerow([t["tradeId"], netting, product_classes[t["assetClass"]],kind,"","","","","USD",amount,amount,maturity,"Schedule"])
    with tempfile.TemporaryDirectory(prefix="mm-book-schedule-", ignore_cleanup_errors=True) as temp:
        input_dir, out, config, analytics = products_config(Path(temp), portfolio, edits)
        (input_dir / "schedule_crif.csv").write_text(stream.getvalue(), encoding="utf-8")
        add_analytic(analytics,"imschedule",{"version":"2.1","crif":"schedule_crif.csv","calculationCurrency":"USD"})
        config.write(input_dir / "ore.xml", encoding="utf-8", xml_declaration=True)
        raw = runner(ORE,input_dir,{"tradeId":scope},DATE)
        reports = clean_reports({k: rows for k, rows in raw["reports"].items() if "schedule" in k.lower() and rows})
        if not reports:
            raise RuntimeError("No schedule margin results returned.")
        return safe_json({"case":"book_schedule","label":"Booked portfolio schedule IM","date":DATE,"currency":"USD",
                          "portfolio":scope,"revision":book["revision"],"marketSignature":signature(edits),
                          "input":"Actual ORE USD NPV, reported notional and maturity; netting set identifiers as booked. Validate legal netting and product classification.",
                          "runId":raw["runId"],"completedAt":now(),"reports":reports,
                          "reportCounts":{k:len(v) for k,v in reports.items()}})


def book_exposure(app, payload, runner, samples, quantile):
    """Native uncollateralised EUR IR risk with explicitly assumed credit and model parameters."""
    import ORE
    book, trades, scope, edits = selected_book(app, payload)
    if any(not ((t["tradeType"] in {"Swap","ForwardRateAgreement"} and t["contractCurrencies"] == ["EUR"]) or
                (t["tradeType"] in {"FxForward","FxOption"} and set(t["contractCurrencies"]) == {"EUR","USD"})) for t in trades):
        raise ValueError("Booked exposure currently supports EUR swaps/FRAs and EUR/USD FX forwards/options only. Other products require a matching simulation model.")
    currencies=["EUR","USD"] if any("USD" in t["contractCurrencies"] for t in trades) else ["EUR"]
    def bounded(key, default, lo, hi):
        v = float(payload.get(key, default))
        if not math.isfinite(v) or not lo <= v <= hi:
            raise ValueError("Invalid " + key)
        return v
    sigma=bounded("irSigma",.01,.0001,.20)
    fx_sigma=bounded("fxSigma",.10,.001,1)
    reversion=bounded("reversion",.03,0,1)
    hazard=bounded("counterpartyHazard",.02,.0001,1)
    own_hazard=bounded("ownHazard",.01,.0001,1)
    recovery=bounded("recovery",.40,0,.99)
    portfolio=build_portfolio(trades)
    if any(node.text and re.fullmatch(r"\d{4}-\d{2}-\d{2}", node.text) and node.text > "2050-02-10" for trade in portfolio for node in trade.iter()):
        raise ValueError("The booked simulation uses a 25-year quarterly grid; a selected trade extends beyond that horizon.")
    # Validate netting identities and avoid arbitrary netting across counterparties.
    nettings={}
    for row, trade in zip(trades, portfolio):
        if not row["counterparty"] or not row["nettingSet"]:
            raise ValueError("Counterparty and netting set must be populated.")
        if row["nettingSet"] in nettings and nettings[row["nettingSet"]]!=row["counterparty"]:
            raise ValueError("Netting set identifiers must be unique across counterparties.")
        nettings[row["nettingSet"]]=row["counterparty"]
    with tempfile.TemporaryDirectory(prefix="mm-book-exposure-", ignore_cleanup_errors=True) as temp:
        input_dir,out,config,analytics=products_config(Path(temp),portfolio,edits)
        model=ET.Element("Simulation")
        params=ET.SubElement(model,"Parameters")
        for k,v in {"Discretization":"Exact","Grid":"100,3M","Calendar":"EUR","Sequence":"SobolBrownianBridge","Scenario":"Simple","Seed":"42","Samples":str(samples)}.items():
            ET.SubElement(params,k).text=v
        cam=ET.SubElement(model,"CrossAssetModel")
        ET.SubElement(cam,"DomesticCcy").text="EUR"
        cs=ET.SubElement(cam,"Currencies")
        for ccy in currencies: ET.SubElement(cs,"Currency").text=ccy
        ET.SubElement(cam,"BootstrapTolerance").text="0.0001"
        ir_models=ET.SubElement(cam,"InterestRateModels")
        for ccy in currencies:
            ir=ET.SubElement(ir_models,"LGM",{"ccy":ccy})
            ET.SubElement(ir,"CalibrationType").text="None"
            for tag,type_tag,val,type_val in [("Volatility","VolatilityType",sigma,"Hagan"),("Reversion","ReversionType",reversion,"HullWhite")]:
                node=ET.SubElement(ir,tag)
                for k,v in {"Calibrate":"N",type_tag:type_val,"ParamType":"Constant","TimeGrid":"","InitialValue":str(val)}.items():
                    ET.SubElement(node,k).text=v
        if "USD" in currencies:
            fx=ET.SubElement(ET.SubElement(cam,"ForeignExchangeModels"),"CrossCcyLGM",{"foreignCcy":"USD"})
            ET.SubElement(fx,"DomesticCcy").text="EUR"
            ET.SubElement(fx,"CalibrationType").text="None"
            sigma_node=ET.SubElement(fx,"Sigma")
            for k,v in {"Calibrate":"N","ParamType":"Constant","TimeGrid":"","InitialValue":str(fx_sigma)}.items():
                ET.SubElement(sigma_node,k).text=v
        ET.SubElement(cam,"InstantaneousCorrelations")
        market=ET.SubElement(model,"Market")
        ET.SubElement(market,"BaseCurrency").text="EUR"
        cs=ET.SubElement(market,"Currencies")
        for ccy in currencies: ET.SubElement(cs,"Currency").text=ccy
        yc=ET.SubElement(ET.SubElement(market,"YieldCurves"),"Configuration")
        for k,v in {"Tenors":"1M,3M,6M,1Y,2Y,3Y,5Y,7Y,10Y,15Y,20Y,30Y","Interpolation":"LogLinear","Extrapolation":"Y"}.items():
            ET.SubElement(yc,k).text=v
        # Include all actual EUR index names used by the selected trades.
        indices=ET.SubElement(market,"Indices")
        index_names={node.text for trade in portfolio for node in trade.findall(".//Index") if node.text}
        for index in sorted(index_names|{"EUR-ESTER","EUR-EONIA"}):
            ET.SubElement(indices,"Index").text=index
        if "USD" in currencies:
            fv=ET.SubElement(market,"FxVolatilities")
            ET.SubElement(fv,"Simulate").text="false"
            ET.SubElement(fv,"ReactionToTimeDecay").text="ConstantVariance"
            ET.SubElement(ET.SubElement(fv,"CurrencyPairs"),"CurrencyPair").text="USDEUR"
            ET.SubElement(fv,"Expiries").text="1M,3M,6M,1Y,2Y,3Y,5Y,10Y"
        cs=ET.SubElement(market,"AggregationScenarioDataCurrencies")
        for ccy in currencies: ET.SubElement(cs,"Currency").text=ccy
        agg=ET.SubElement(market,"AggregationScenarioDataIndices")
        for index in sorted(index_names):
            ET.SubElement(agg,"Index").text=index
        ET.ElementTree(model).write(input_dir/"mm_simulation.xml",encoding="utf-8",xml_declaration=True)
        # Construct explicitly assumed flat hazard curves, without overwriting market credit inputs.
        curves=ET.parse(input_dir/"curveconfig.xml")
        curveparent=curves.getroot().find("DefaultCurves")
        template=curveparent.find("DefaultCurve")
        # Pick the hazard-rate example rather than a CDS spread bootstrap curve.
        template=next(c for c in curveparent if c.findtext("./Configurations/Configuration/Type")=="HazardRate")
        tm=ET.parse(input_dir/"todaysmarket.xml")
        if "USD" in currencies:
            vols=tm.getroot().find("SwaptionVolatilities[@id='default']")
            if vols.find("SwaptionVolatility[@key='USD']") is None:
                existing=vols.find("SwaptionVolatility[@key='USD-SOFR']")
                ET.SubElement(vols,"SwaptionVolatility",{"key":"USD"}).text=existing.text
        defaults=tm.getroot().find("DefaultCurves[@id='default']")
        credit_names=sorted(set(nettings.values())|{"MM_OWN_BANK"})
        for i,name in enumerate(credit_names):
            curveid="MMRISK"+str(i)
            curve=copy.deepcopy(template)
            curve.find("CurveId").text=curveid
            curve.find("CurveDescription").text="MM assumed constant hazard " + name
            curve.find("Currency").text="EUR"
            conf=curve.find("./Configurations/Configuration")
            conf.find("RecoveryRate").text="RECOVERY_RATE/RATE/"+curveid+"/SR/EUR"
            quotes=conf.find("Quotes")
            for q in list(quotes): quotes.remove(q)
            ET.SubElement(quotes,"Quote").text="HAZARD_RATE/RATE/"+curveid+"/SR/EUR/1Y"
            curveparent.append(curve)
            for previous in list(defaults):
                if previous.get("name")==name: defaults.remove(previous)
            ET.SubElement(defaults,"DefaultCurve",{"name":name}).text="Default/EUR/"+curveid
            with (input_dir/"marketdata.csv").open("a",encoding="utf-8") as f:
                f.write(DATE+",RECOVERY_RATE/RATE/"+curveid+"/SR/EUR,"+str(recovery)+"\n")
                f.write(DATE+",HAZARD_RATE/RATE/"+curveid+"/SR/EUR/1Y,"+str(own_hazard if name=="MM_OWN_BANK" else hazard)+"\n")
        curves.write(input_dir/"curveconfig.xml",encoding="utf-8",xml_declaration=True)
        tm.write(input_dir/"todaysmarket.xml",encoding="utf-8",xml_declaration=True)
        ns=ET.Element("NettingSetDefinitions")
        for key in nettings:
            node=ET.SubElement(ns,"NettingSet")
            ET.SubElement(node,"NettingSetId").text=key
            ET.SubElement(node,"ActiveCSAFlag").text="false"
        ET.ElementTree(ns).write(input_dir/"mm_netting.xml",encoding="utf-8",xml_declaration=True)
        add_analytic(analytics,"npv",{"baseCurrency":"EUR"})
        add_analytic(analytics,"simulation",{"simulationConfigFile":"mm_simulation.xml","pricingEnginesFile":"pricingengine.xml","baseCurrency":"EUR","observationModel":"Disable","cubeFile":"cube.csv.gz","aggregationScenarioDataFileName":"scenariodata.csv.gz"})
        add_analytic(analytics,"xva",{"useXvaRunner":"N","csaFile":"mm_netting.xml","cubeFile":"cube.csv.gz","scenarioFile":"scenariodata.csv.gz","baseCurrency":"EUR","exposureProfiles":"Y","exposureProfilesByTrade":"Y","quantile":str(quantile),"cva":"Y","dva":"Y","dvaName":"MM_OWN_BANK"})
        config.write(input_dir/"ore.xml",encoding="utf-8",xml_declaration=True)
        raw=runner(ORE,input_dir,{"tradeId":scope},DATE)
        reports=clean_reports({k:v for k,v in raw["reports"].items() if relevant(k) and v})
        mark_uncomputed_xva(reports)
        if not any("exposure" in k for k in reports):
            log = out / "log.txt"
            detail = ""
            if log.is_file():
                lines = log.read_text(encoding="utf-8", errors="replace").splitlines()
                detail = " | ".join(line[-350:] for line in lines if "error" in line.lower() or "exception" in line.lower())[-1800:]
            raise RuntimeError("No exposure profiles returned. " + detail)
        return safe_json({"case":"book_exposure","label":"Booked EUR/USD IR & FX exposure / PFE / CVA / DVA","date":DATE,"currency":"EUR",
                          "portfolio":scope,"revision":book["revision"],"marketSignature":signature(edits),
                          "input":"Uncollateralised EUR IR/FX positions; explicit constant LGM, FX volatility and flat hazard assumptions (not calibrated credit or production CSA inputs)",
                          "assumptions":{"irSigma":sigma,"fxSigma":fx_sigma,"reversion":reversion,"counterpartyHazard":hazard,"ownHazard":own_hazard,"recovery":recovery},
                          "runId":raw["runId"],"completedAt":now(),"samples":samples,"quantile":quantile,"simulationGrid":"100 quarterly steps (25 years)","reports":reports,
                          "reportCounts":{k:len(v) for k,v in reports.items()}})


def register_advanced_routes(app, runner, run_lock):
    @bp.get("/api/advanced-risk/cases")
    def cases():
        return jsonify({"cases": [{"id": k, **v} for k, v in CASES.items()]})

    @bp.get("/api/advanced-risk/results")
    def results():
        with database(app.config["BLOTTER_DB"]) as conn:
            saved = {}
            for key in CASES:
                row = conn.execute("SELECT value FROM metadata WHERE key=?", ("advanced_" + key,)).fetchone()
                if row:
                    saved[key] = json.loads(row[0])
                    if "revision" in saved[key]:
                        saved[key]["stale"] = saved[key]["revision"] != revision(conn)
                else:
                    file = Path(__file__).parent / "sample_reports" / ("advanced_" + key + ".json")
                    if file.is_file():
                        archived = json.loads(file.read_text(encoding="utf-8"))
                        if "revision" not in archived or revision(conn) == archived["revision"] == 1:
                            archived["reference"] = True
                            saved[key] = archived
            return jsonify(saved)

    @bp.post("/api/advanced-risk/book-var")
    def book_var():
        try:
            return jsonify(factor_var(app, request.get_json(silent=True) or {}))
        except (ValueError, TypeError, KeyError) as exc:
            return jsonify({"error": str(exc)}), 400

    @bp.post("/api/advanced-risk/run")
    def start():
        try:
            p = request.get_json(silent=True) or {}
            key = p.get("case")
            if key not in CASES:
                raise ValueError("Unknown native analytic case.")
            samples = int(p.get("samples", 256))
            quantile = float(p.get("quantile", .95))
            if samples not in (128, 256, 512, 1024) or quantile not in (.95, .975, .99):
                raise ValueError("Choose a supported path count and PFE quantile.")
            with LOCK:
                if any(x["state"] == "running" for x in JOBS.values()):
                    return jsonify({"error": "Another advanced analytics run is in progress."}), 409
                for previous in list(JOBS)[:-7]:
                    JOBS.pop(previous, None)
                jid = str(uuid.uuid4())
                JOBS[jid] = {"jobId": jid, "state": "running", "case": key, "step": "Waiting for pricing engine"}
            def worker():
                try:
                    with app.app_context(), run_lock:
                        with LOCK:
                            JOBS[jid]["step"] = "ORE native calculation in progress"
                        if key == "book_exposure":
                            data = book_exposure(app, p, runner, samples, quantile)
                        elif key == "book_schedule":
                            data = book_schedule(app, p, runner)
                        else:
                            data = native_case(key, samples, quantile, p.get("crif"), runner)
                        with database(app.config["BLOTTER_DB"]) as conn:
                            if "revision" in data and revision(conn) != data["revision"]:
                                raise RuntimeError("Trade book changed during calculation. Run again.")
                            conn.execute("INSERT OR REPLACE INTO metadata VALUES (?, ?)",
                                         ("advanced_" + key, json.dumps(data, allow_nan=False)))
                        sync_archive(app)
                        with LOCK:
                            JOBS[jid].update(state="complete", step="Completed", result=data)
                except Exception as exc:
                    app.logger.exception("Native risk calculation failed")
                    with LOCK:
                        JOBS[jid].update(state="failed", step="Failed", error=str(exc))
            threading.Thread(target=worker, daemon=True).start()
            return jsonify(JOBS[jid]), 202
        except (ValueError, TypeError) as exc:
            return jsonify({"error": str(exc)}), 400

    @bp.get("/api/advanced-risk/job/<job_id>")
    def job(job_id):
        with LOCK:
            item = JOBS.get(job_id)
            return jsonify(dict(item)) if item else (jsonify({"error": "Job not found."}), 404)

    app.register_blueprint(bp)

