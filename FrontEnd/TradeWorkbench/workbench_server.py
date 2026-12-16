"""Local browser workbench for single-trade ORE valuation.

Run from the repository root with:
    python FrontEnd/TradeWorkbench/workbench_server.py
"""
from __future__ import annotations

import argparse
import json
import math
import shutil
import tempfile
import threading
import time
import uuid
import xml.etree.ElementTree as ET
from datetime import datetime
from pathlib import Path
from typing import Any

from flask import Flask, jsonify, render_template, request

from archive_store import archive_ore, archive_sample_markets, protect, register_archive, sync_archive

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_INPUT_DIR = ROOT / "Examples" / "ORE-API" / "Input"
RUN_LOCK = threading.Lock()
app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 16 * 1024 * 1024


def _date_yyyymmdd(value: str) -> str:
    return datetime.strptime(value, "%Y-%m-%d").strftime("%Y%m%d")


def _market_file_text(raw: str, valuation_date: str) -> str:
    if not isinstance(raw, str) or not raw.strip():
        raise ValueError("Market data is required. Upload an ORE market data file or load the example snapshot.")
    rows = []
    for line_number, line in enumerate(raw.splitlines(), 1):
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        columns = line.split()
        if len(columns) != 3:
            raise ValueError("Market data line " + str(line_number) + " must have date, quote label and value.")
        try:
            quote_value = float(columns[2])
        except ValueError as exc:
            raise ValueError("Market data line " + str(line_number) + " has a non-numeric quote value.") from exc
        if not math.isfinite(quote_value):
            raise ValueError("Market data line " + str(line_number) + " must have a finite quote value.")
        if len(columns[0]) != 8 or not columns[0].isdigit():
            raise ValueError("Market data line " + str(line_number) + " must use ORE date format YYYYMMDD.")
        if columns[0] != valuation_date:
            raise ValueError("Market data date " + columns[0] + " does not match valuation date " + valuation_date + ".")
        rows.append(" ".join(columns))
    if not rows:
        raise ValueError("No market data quotes were found.")
    return "\n".join(rows) + "\n"


def _portfolio_xml(trade: dict[str, Any]) -> str:
    trade_id = str(trade.get("tradeId", "")).strip()
    if not trade_id or len(trade_id) > 64:
        raise ValueError("Trade ID is required and must be 64 characters or fewer.")
    if any(ch in trade_id for ch in "<>\r\n"):
        raise ValueError("Trade ID contains invalid characters.")

    currency = str(trade.get("currency", "EUR")).upper()
    index = str(trade.get("index", "")).strip()
    counterparty = str(trade.get("counterparty", "")).strip()
    netting_set = str(trade.get("nettingSet", "")).strip() or counterparty
    start = _date_yyyymmdd(str(trade.get("startDate", "")))
    end = _date_yyyymmdd(str(trade.get("maturityDate", "")))
    if start >= end:
        raise ValueError("Maturity date must be after the effective date.")
    notional = float(trade.get("notional", 0))
    fixed_rate = float(trade.get("fixedRate", 0)) / 100.0
    spread = float(trade.get("spreadBps", 0)) / 10000.0
    if notional <= 0:
        raise ValueError("Notional must be greater than zero.")
    if not index or any(ch in index for ch in "<>\r\n"):
        raise ValueError("Choose a valid floating index.")

    root = ET.Element("Portfolio")
    trade_node = ET.SubElement(root, "Trade", {"id": trade_id})
    ET.SubElement(trade_node, "TradeType").text = "Swap"
    envelope = ET.SubElement(trade_node, "Envelope")
    ET.SubElement(envelope, "CounterParty").text = counterparty
    ET.SubElement(envelope, "NettingSetId").text = netting_set
    ET.SubElement(envelope, "AdditionalFields")

    swap = ET.SubElement(trade_node, "SwapData")
    leg_values = [
        ("Fixed", str(trade.get("fixedPayer", "false")).lower() == "true",
         str(trade.get("fixedFrequency", "1Y")), str(trade.get("fixedDayCounter", "30/360"))),
        ("Floating", str(trade.get("floatPayer", "true")).lower() == "true",
         str(trade.get("floatFrequency", "6M")), str(trade.get("floatDayCounter", "A360"))),
    ]
    for leg_type, payer, tenor, day_counter in leg_values:
        leg = ET.SubElement(swap, "LegData")
        ET.SubElement(leg, "LegType").text = leg_type
        ET.SubElement(leg, "Payer").text = "true" if payer else "false"
        ET.SubElement(leg, "Currency").text = currency
        notionals = ET.SubElement(leg, "Notionals")
        ET.SubElement(notionals, "Notional").text = format(notional, ".10g")
        ET.SubElement(leg, "DayCounter").text = day_counter
        payment_convention = "F" if leg_type == "Fixed" else str(trade.get("paymentConvention", "MF"))
        ET.SubElement(leg, "PaymentConvention").text = payment_convention
        if leg_type == "Fixed":
            fixed = ET.SubElement(leg, "FixedLegData")
            rates = ET.SubElement(fixed, "Rates")
            ET.SubElement(rates, "Rate").text = format(fixed_rate, ".12g")
        else:
            floating = ET.SubElement(leg, "FloatingLegData")
            ET.SubElement(floating, "Index").text = index
            spreads = ET.SubElement(floating, "Spreads")
            ET.SubElement(spreads, "Spread").text = format(spread, ".12g")
            ET.SubElement(floating, "IsInArrears").text = "false"
            ET.SubElement(floating, "FixingDays").text = "2"
        schedule = ET.SubElement(leg, "ScheduleData")
        rules = ET.SubElement(schedule, "Rules")
        ET.SubElement(rules, "StartDate").text = start
        ET.SubElement(rules, "EndDate").text = end
        ET.SubElement(rules, "Tenor").text = tenor
        ET.SubElement(rules, "Calendar").text = str(trade.get("calendar", "TARGET"))
        ET.SubElement(rules, "Convention").text = payment_convention
        ET.SubElement(rules, "TermConvention").text = payment_convention
        ET.SubElement(rules, "Rule").text = "Forward"
        ET.SubElement(rules, "EndOfMonth")
        ET.SubElement(rules, "FirstDate")
        ET.SubElement(rules, "LastDate")

    return '<?xml version="1.0"?>\n' + ET.tostring(root, encoding="unicode")


def _ore_input_xml(input_dir: Path, output_dir: Path, valuation_date: str, currency: str) -> str:
    setup_values = {
        "inputPath": str(input_dir.resolve()),
        "outputPath": str(output_dir.resolve()),
        "asofDate": valuation_date,
        "marketDataFile": "market.txt",
        "fixingDataFile": "fixings.txt",
        "implyTodaysFixings": "N",
        "logFile": "ore.log",
        "curveConfigFile": "curveconfig.xml",
        "conventionsFile": "conventions.xml",
        "marketConfigFile": "todaysmarket.xml",
        "pricingEnginesFile": "pricingengine.xml",
        "portfolioFile": "portfolio.xml",
    }
    root = ET.Element("ORE")
    setup = ET.SubElement(root, "Setup")
    for name, value in setup_values.items():
        ET.SubElement(setup, "Parameter", {"name": name}).text = value
    markets = ET.SubElement(root, "Markets")
    for name in ("pricing", "simulation", "fxcalibration", "lgmcalibration"):
        ET.SubElement(markets, "Parameter", {"name": name}).text = "collateral_" + currency.lower()
    analytics = ET.SubElement(root, "Analytics")
    for analytic_type, active in (("npv", "Y"), ("cashflow", "Y"), ("curves", "Y")):
        analytic = ET.SubElement(analytics, "Analytic", {"type": analytic_type})
        ET.SubElement(analytic, "Parameter", {"name": "active"}).text = active
        if analytic_type == "npv":
            ET.SubElement(analytic, "Parameter", {"name": "baseCurrency"}).text = currency
        if analytic_type == "cashflow":
            ET.SubElement(analytic, "Parameter", {"name": "includePastCashflows"}).text = "N"
        if analytic_type == "curves":
            ET.SubElement(analytic, "Parameter", {"name": "configuration"}).text = "default"
            ET.SubElement(analytic, "Parameter", {"name": "grid"}).text = "240,1M"
    return '<?xml version="1.0"?>\n' + ET.tostring(root, encoding="unicode")


def _report_to_rows(report: Any) -> list[dict[str, Any]]:
    result: dict[str, list[Any]] = {}
    for column in range(report.columns()):
        name = str(report.header(column))
        column_type = report.columnType(column)
        if column_type == 0:
            values = list(report.dataAsSize(column))
        elif column_type == 1:
            values = list(report.dataAsReal(column))
        elif column_type == 2:
            values = list(report.dataAsString(column))
        elif column_type == 3:
            values = [value.ISO() for value in report.dataAsDate(column)]
        elif column_type == 4:
            values = [str(value) for value in report.dataAsPeriod(column)]
        else:
            values = [str(value) for value in report.dataAsString(column)]
        result[name] = values
    count = max((len(values) for values in result.values()), default=0)
    return [{key: values[row] for key, values in result.items() if row < len(values)} for row in range(count)]


def _run_ore(trade: dict[str, Any], market_data: str, fixing_data: str) -> dict[str, Any]:
    try:
        import ORE
    except ImportError as exc:
        raise RuntimeError("ORE Python bindings are not installed in this environment. Install/build the fork's ORE Python module, then restart the workbench.") from exc

    valuation_date = str(trade.get("valuationDate", ""))
    _date_yyyymmdd(valuation_date)
    portfolio = _portfolio_xml(trade)
    market = _market_file_text(market_data, _date_yyyymmdd(valuation_date))
    with tempfile.TemporaryDirectory(prefix="ore-workbench-", ignore_cleanup_errors=True) as temporary:
        run_dir = Path(temporary)
        input_dir = run_dir / "Input"
        output_dir = run_dir / "Output"
        input_dir.mkdir()
        output_dir.mkdir()
        template_dir = Path(app.config["ORE_INPUT_DIR"])
        if not template_dir.is_dir():
            raise RuntimeError("ORE input template directory is missing: " + str(template_dir))
        for source in template_dir.iterdir():
            if source.is_file() and source.suffix.lower() == ".xml" and source.name not in {"ore.xml", "portfolio.xml"}:
                shutil.copy2(source, input_dir / source.name)
        for required in ("curveconfig.xml", "conventions.xml", "todaysmarket.xml", "pricingengine.xml"):
            if not (input_dir / required).is_file():
                raise RuntimeError("Required ORE configuration is missing from the template directory: " + required)
        (input_dir / "portfolio.xml").write_text(portfolio, encoding="utf-8")
        (input_dir / "market.txt").write_text(market, encoding="utf-8")
        (input_dir / "fixings.txt").write_text(fixing_data or "", encoding="utf-8")
        (input_dir / "ore.xml").write_text(
            _ore_input_xml(input_dir, output_dir, _date_yyyymmdd(valuation_date), str(trade.get("currency", "EUR")).upper()),
            encoding="utf-8",
        )

        return _run_ore_application(ORE, input_dir, trade, valuation_date)


def _run_ore_application(ORE: Any, input_dir: Path, trade: dict[str, Any], valuation_date: str) -> dict[str, Any]:
    result = _run_ore_native(ORE, input_dir, trade, valuation_date)
    protect(app, archive_ore, input_dir, result)
    return result


def _run_ore_native(ORE: Any, input_dir: Path, trade: dict[str, Any], valuation_date: str) -> dict[str, Any]:
    """Run ORE in a nested scope so SWIG objects release file handles before temp cleanup."""
    started = time.perf_counter()
    parameters = ORE.Parameters()
    parameters.fromFile(str(input_dir / "ore.xml"))
    ore_app = ORE.OREApp(parameters, True)
    success = ore_app.run()
    elapsed_ms = round((time.perf_counter() - started) * 1000)
    if success is False:
        raise RuntimeError("ORE returned an unsuccessful run. Review the input configuration and quote coverage.")
    reports: dict[str, list[dict[str, Any]]] = {}
    for name in ore_app.getReportNames():
        report = ore_app.getReport(name)
        reports[str(name)] = _report_to_rows(report)
    return {
        "runId": str(uuid.uuid4()),
        "tradeId": str(trade.get("tradeId")),
        "valuationDate": valuation_date,
        "elapsedMs": elapsed_ms,
        "reports": reports,
    }


@app.get("/")
def index():
    return render_template("index.html", active_page="pricer")


@app.get("/market-data")
@app.get("/market-data/<asset>")
def market_data(asset="all"):
    if asset not in {"all", "rates", "fx", "equity", "bonds", "credit", "commodity", "inflation", "cross", "fixings"}:
        return "Unknown market data asset class", 404
    return render_template("market.html", active_page="market", asset=asset)


@app.get("/portfolio-risk")
def portfolio_risk():
    return render_template("portfolio_risk.html", active_page="risk")

@app.get("/trade-blotter")
def trade_blotter():
    return render_template("blotter.html", active_page="blotter")


@app.get("/advanced-risk")
def advanced_risk():
    return render_template("advanced_risk.html", active_page="advanced")


@app.get("/api/health")
def health():
    try:
        import ORE  # noqa: F401
        engine = "available"
    except ImportError:
        engine = "not-installed"
    return jsonify({"status": "ok", "engine": engine, "archive": app.config.get("MM_ARCHIVE_STATUS", "pending")})


@app.get("/api/market-template")
def market_template():
    input_dir = Path(app.config["ORE_INPUT_DIR"])
    market_path = input_dir / "market_20160205.txt"
    fixing_path = input_dir / "fixings_20160205.txt"
    if not market_path.is_file():
        return jsonify({"error": "The example market snapshot is not present. Upload your own ORE market data file."}), 404
    return jsonify({
        "valuationDate": "2016-02-05",
        "marketData": market_path.read_text(encoding="utf-8"),
        "fixingData": fixing_path.read_text(encoding="utf-8") if fixing_path.is_file() else "",
        "label": "ORE example snapshot · 05 Feb 2016",
    })


@app.post("/api/price")
def price():
    payload = request.get_json(silent=True) or {}
    trade = payload.get("trade") or {}
    try:
        with RUN_LOCK:
            result = _run_ore(trade, payload.get("marketData", ""), payload.get("fixingData", ""))
        return jsonify(result)
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
    except RuntimeError as exc:
        return jsonify({"error": str(exc)}), 503
    except Exception as exc:
        app.logger.exception("ORE workbench run failed")
        return jsonify({"error": "ORE valuation failed: " + str(exc)}), 500


from product_samples import register_product_routes

register_product_routes(app, _run_ore_application, RUN_LOCK)

from blotter import database, register_blotter_routes

register_blotter_routes(app, _run_ore_application, RUN_LOCK)

from portfolio_analytics import register_risk_routes

register_risk_routes(app, _run_ore_application, RUN_LOCK)

from advanced_risk import register_advanced_routes

register_advanced_routes(app, _run_ore_application, RUN_LOCK)

from risk_control import register_control_routes
register_control_routes(app, _run_ore_application, RUN_LOCK)

from market_governance import register_governance_routes
register_governance_routes(app, _run_ore_application, RUN_LOCK)

from structured_risk import register_structured_routes
register_structured_routes(app, _run_ore_application, RUN_LOCK)

from enterprise_stress import register_stress_routes
register_stress_routes(app, _run_ore_application, RUN_LOCK)

from counterparty_risk import register_ccr_routes
register_ccr_routes(app, _run_ore_application, RUN_LOCK)

from institutional import register_institution_routes
register_institution_routes(app, _run_ore_application, RUN_LOCK)
register_archive(app)


def main() -> None:
    parser = argparse.ArgumentParser(description="Local ORE trade workbench")
    parser.add_argument("--input-dir", type=Path, default=DEFAULT_INPUT_DIR,
                        help="Directory containing the fork's ORE API example XML configurations and sample market data")
    parser.add_argument("--host", default="127.0.0.1", help="Bind address (default: local machine only)")
    parser.add_argument("--port", type=int, default=8765)
    args = parser.parse_args()
    if args.host not in ("127.0.0.1","localhost","::1"):
        parser.error("MM uses a local development server. Bind only to loopback; deploy an independently secured production host separately.")
    app.config["ORE_INPUT_DIR"] = args.input_dir.resolve()
    # Seed the normal trade book before backfilling it into the companion archive.
    with database(app.config["BLOTTER_DB"]):
        pass
    sync_archive(app)
    protect(app, archive_sample_markets)
    app.run(host=args.host, port=args.port, debug=False, threaded=True)


if __name__ == "__main__":
    main()

