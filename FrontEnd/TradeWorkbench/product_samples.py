"""Sample-driven single-deal workbench using the fork's Products example suite."""
from __future__ import annotations

import csv
import math
import re
import shutil
import tempfile
import xml.etree.ElementTree as ET
from functools import lru_cache
from pathlib import Path

from flask import Blueprint, jsonify, request
from custom_fcn import TYPE as FCN_TYPE, SAMPLE as FCN_SAMPLE, parse as parse_fcn, price_portfolio as price_fcn_portfolio

ROOT = Path(__file__).resolve().parents[2]
PRODUCTS = ROOT / "Examples" / "Products"
INPUT = PRODUCTS / "Input"
TRADE_DIR = PRODUCTS / "Example_Trades"
DATE = "2025-02-10"
DEMO_DATE = "2026-02-16"
MARKET_DATES = {DATE: "Original ORE historical market", DEMO_DATE: "Synthetic demo market"}
_FX_MOVES = {"EUR": 1.007, "GBP": 1.004, "JPY": 0.994, "CHF": 1.002, "AUD": 1.006, "CAD": 0.998}
_RATE_MOVES = {"USD": 0.0004, "EUR": 0.00025, "GBP": 0.00035, "JPY": 0.0001, "CHF": 0.00015}


def market_date(value):
    if not isinstance(value, str) or value not in MARKET_DATES:
        raise ValueError("Choose February 10, 2025 or February 16, 2026.")
    return value


def market_source(as_of):
    return "ORE Products " + ("historical example" if as_of == DATE else "synthetic demo market (not observed)")


def demo_quote(label, raw):
    parts = label.split("/")
    family, kind = (parts + [""])[:2]
    if family in ("FX", "FXFWD") and kind in ("RATE", "FORWARD_POINTS") and len(parts) >= 4:
        return format(float(raw) * _FX_MOVES.get(parts[2], 1) / _FX_MOVES.get(parts[3], 1), ".15g")
    if family in ("IR_SWAP", "MM", "FRA", "ZERO") and kind == "RATE" and len(parts) > 2 and parts[2] in _RATE_MOVES:
        return format(float(raw) + _RATE_MOVES[parts[2]], ".15g")
    if family == "EQUITY" and kind == "PRICE":
        return format(float(raw) * 1.012, ".15g")
    return raw
GROUPS = {"IR": "rates", "IRFX": "rates", "FX": "fx", "Equity": "equity",
          "Exotic": "structured", "Scripted": "structured", "Hybrid": "structured"}
NUMERIC = re.compile(r"^[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?$")
bp = Blueprint("product_samples", __name__)


@lru_cache(maxsize=1)
def catalog():
    result = {}
    for path in sorted(TRADE_DIR.glob("*.xml")):
        group = GROUPS.get(path.stem.split("_", 1)[0])
        if not group:
            continue
        root = ET.parse(path).getroot()
        trades = root.findall("Trade") if root.tag == "Portfolio" else []
        for i, trade in enumerate(trades):
            key = f"{path.stem}:{i}"
            product = trade.findtext("TradeType", "")
            if not product:
                continue
            label = path.stem.split("_", 1)[1].replace("_", " ")
            if len(trades) > 1:
                label += f" - {trade.get('id', i)}"
            result[key] = {"id": key, "assetClass": group, "label": label,
                           "tradeType": product, "tradeId": trade.get("id", ""),
                           "source": str(path.relative_to(ROOT)).replace("\\", "/"), "index": i}
    result[FCN_SAMPLE] = {"id": FCN_SAMPLE, "assetClass": "equity", "label": "Custom - Autocallable - FCN",
                          "tradeType": FCN_TYPE, "tradeId": "MM-EQ-FCN-001",
                          "source": "FrontEnd/TradeWorkbench/custom_fcn.xml", "index": 0}
    return result


def load_trade(sample_id):
    sample = catalog().get(sample_id)
    if not sample:
        raise ValueError("Unknown product sample.")
    source = ROOT / sample["source"]
    trade = ET.parse(source).getroot().findall("Trade")[sample["index"]]
    return sample, trade


def leaves(node, prefix=(), names=()):
    """Stable child positions preserve repeated legs, schedules, attributes and nesting."""
    counts = {}
    for i, child in enumerate(node):
        counts[child.tag] = counts.get(child.tag, 0) + 1
        part = child.tag + (f" [{counts[child.tag]}]" if counts[child.tag] > 1 else "")
        path = prefix + (i,)
        trail = names + (part,)
        if len(child):
            yield from leaves(child, path, trail)
        elif child.text is not None and child.text.strip() and child.tag not in {"TradeType", "valuation_date"}:
            value = child.text.strip()
            yield path, trail, child, value


def fields(trade):
    return [{"key": ".".join(map(str, path)), "label": names[-1],
             "group": " / ".join(names[:-1]), "value": value,
             "numeric": bool(NUMERIC.fullmatch(value)), "attributes": node.attrib}
            for path, names, node, value in leaves(trade)]


@lru_cache(maxsize=1)
def pricing_engines():
    root = ET.parse(INPUT / "pricingengine.xml").getroot()
    return {p.get("type"): {"model": p.findtext("Model", ""), "engine": p.findtext("Engine", ""),
                           "parameters": [{ "name": x.get("name"), "value": x.text or ""}
                                          for x in p.findall("./ModelParameters/Parameter")]}
            for p in root.findall("Product") if p.get("type")}


def model_options(sample):
    if sample["id"] == FCN_SAMPLE:
        return [{"product": FCN_TYPE, "model": "Correlated GBM, three HKD equities", "engine": "MM Monte Carlo / ORE Hong Kong calendar", "parameters": [{"name": "Observation", "value": "Daily scheduled closes"}, {"name": "Settlement", "value": "Physical below maturity strike; no knock-in"}]}]
    engines = pricing_engines()
    trade_type = sample["tradeType"]
    aliases = {"Swaption": ["EuropeanSwaption", "BermudanSwaption", "AmericanSwaption"],
               "ScriptedTrade": ["ScriptedTrade"], "ForwardRateAgreement": ["ForwardRateAgreement", "FRA"]}
    keys = [trade_type] + aliases.get(trade_type, [])
    return [{"product": k, **engines[k]} for k in dict.fromkeys(keys) if k in engines]


@lru_cache(maxsize=2)
def snapshot(as_of=DATE):
    market_date(as_of)
    if as_of != DATE:
        return [[as_of, quote, demo_quote(quote, value)] for _, quote, value in snapshot()]
    text = (INPUT / "marketdata.csv").read_text(encoding="utf-8-sig")
    rows = []
    for raw in csv.reader(text.splitlines()):
        if not raw or raw[0].startswith("#"):
            continue
        if len(raw) != 3:
            raise RuntimeError("Unexpected example market data row.")
        rows.append(raw)
    return rows


@bp.get("/api/instruments")
def instruments():
    return jsonify({"samples": list(catalog().values()), "valuationDate": DATE,
                    "marketSource": "Examples/Products/Input/marketdata.csv"})


@bp.get("/api/instruments/<sample_id>")
def instrument(sample_id):
    try:
        sample, trade = load_trade(sample_id)
        return jsonify({**sample, "fields": fields(trade), "models": model_options(sample),
                        "valuationDate": trade.findtext("./MarketAndModel/ValuationDate", DATE), "currency": "HKD" if sample_id == FCN_SAMPLE else "USD",
                        "sampleXml": ET.tostring(trade, encoding="unicode")})
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 404


@bp.get("/api/product-market")
def product_market():
    try:
        as_of = market_date(request.args.get("date", DATE))
    except ValueError as exc:
        return jsonify(error=str(exc)), 400
    rows = snapshot(as_of)
    families = {}
    for _, quote, _ in rows:
        family = quote.split("/", 1)[0]
        families[family] = families.get(family, 0) + 1
    return jsonify({"rows": rows, "families": families, "valuationDate": as_of, "marketDates": MARKET_DATES,
                    "fixingCount": sum(1 for line in (INPUT / "fixings.csv").open(encoding="utf-8-sig")
                                       if line.strip() and not line.startswith("#")),
                    "source": market_source(as_of)})


@bp.get("/api/product-fixings")
def product_fixings():
    with (INPUT / "fixings.csv").open(encoding="utf-8-sig", newline="") as stream:
        rows = [row for row in csv.reader(stream)
                if len(row) == 3 and not row[0].startswith("#")]
    return jsonify({"rows": rows, "valuationDate": DATE,
                    "source": "Products example historical fixings"})


def edited_trade(sample_id, trade_id, edits):
    sample, trade = load_trade(sample_id)
    if not isinstance(trade_id, str) or not trade_id.strip() or len(trade_id) > 100:
        raise ValueError("Enter a trade ID of 1 to 100 characters.")
    if not isinstance(edits, dict):
        raise ValueError("Trade edits must be an object.")
    trade.set("id", trade_id.strip())
    allowed = {".".join(map(str, p)): (node, original) for p, _, node, original in leaves(trade)}
    for key, value in edits.items():
        if key not in allowed or not isinstance(value, str):
            raise ValueError("Unknown or invalid trade field.")
        node, original = allowed[key]
        value = value.strip()
        if not value or len(value) > (40000 if sample_id == FCN_SAMPLE and node.tag in {"HistoricalCloses", "DisruptedDays"} else 2000):
            raise ValueError("Invalid trade field: " + node.tag)
        if NUMERIC.fullmatch(original):
            value = value.replace(",", "")
            if not NUMERIC.fullmatch(value) or not math.isfinite(float(value)):
                raise ValueError("Invalid number: " + node.tag)
        node.text = value
    if sample_id == FCN_SAMPLE:
        parse_fcn(trade)
    portfolio = ET.Element("Portfolio")
    portfolio.append(trade)
    return sample, portfolio


def write_market(path, changes, as_of=DATE):
    if not isinstance(changes, dict):
        raise ValueError("Market changes must be an object.")
    rows = snapshot(as_of)
    validated = {}
    for key, value in changes.items():
        if not str(key).isdigit() or not 0 <= int(key) < len(rows):
            raise ValueError("Unknown market quote.")
        value = str(value).replace(",", "").strip()
        if not NUMERIC.fullmatch(value) or not math.isfinite(float(value)):
            raise ValueError("Invalid market quote value.")
        validated[int(key)] = value
    with path.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.writer(stream, lineterminator="\n")
        for i, (date, label, value) in enumerate(rows):
            writer.writerow((date, label, validated.get(i, value)))


def run_portfolio(portfolio, currency, market_edits, runner, run_label="PORTFOLIO", npv_only=False, as_of=DATE):
    """Price an arbitrary portfolio of the validated sample trade definitions."""
    currency = str(currency).upper()
    custom = [t for t in portfolio if t.findtext("TradeType") == FCN_TYPE]
    if custom:
        if len(custom) != len(portfolio):
            raise ValueError("Custom FCNs use their own 2026 market inputs; value them in a separate FCN portfolio, not with the ORE 2025 snapshot.")
        return price_fcn_portfolio(custom, currency, npv_only)
    market_date(as_of)
    import ORE
    if len(portfolio) == 0:
        raise ValueError("Select at least one booked trade.")
    if not re.fullmatch(r"[A-Z]{3}", currency):
        raise ValueError("Choose a three-letter reporting currency.")
    with tempfile.TemporaryDirectory(prefix="ore-pricer-product-", ignore_cleanup_errors=True) as temporary:
        run_dir = Path(temporary)
        input_dir, output_dir = run_dir / "Input", run_dir / "Output"
        input_dir.mkdir()
        output_dir.mkdir()
        # Preserve the example's model, conventions, curves, script library and reference data.
        for source in INPUT.iterdir():
            if source.is_file() and source.name not in {"portfolio.xml", "ore.xml", "marketdata.csv"}:
                shutil.copy2(source, input_dir / source.name)
        ET.ElementTree(portfolio).write(input_dir / "portfolio.xml", encoding="utf-8", xml_declaration=True)
        write_market(input_dir / "marketdata.csv", market_edits, as_of)
        config = ET.parse(INPUT / "ore.xml")
        root = config.getroot()
        setup = root.find("Setup")
        for key, value in {"inputPath": str(input_dir), "outputPath": str(output_dir),
                           "continueOnError": "false", "asofDate": as_of}.items():
            node = setup.find(f"Parameter[@name='{key}']")
            if node is None:
                node = ET.SubElement(setup, "Parameter", {"name": key})
            node.text = value
        root.find("./Analytics/Analytic[@type='npv']/Parameter[@name='baseCurrency']").text = currency
        root.find("./Analytics/Analytic[@type='cashflow']/Parameter[@name='active']").text = "N" if npv_only else "Y"
        if npv_only:
            for analytic in root.findall("./Analytics/Analytic"):
                if analytic.get("type") != "npv":
                    active = analytic.find("Parameter[@name='active']")
                    if active is not None:
                        active.text = "N"
            extra = root.find("./Analytics/Analytic[@type='npv']/Parameter[@name='additionalResults']")
            if extra is not None:
                extra.text = "N"
        config.write(input_dir / "ore.xml", encoding="utf-8", xml_declaration=True)
        result = runner(ORE, input_dir, {"tradeId": run_label}, as_of)
        result["reportingCurrency"] = currency
        return result


def run_product(payload, runner):
    sample, portfolio = edited_trade(payload.get("sampleId"), payload.get("tradeId"), payload.get("fields", {}))
    result = run_portfolio(portfolio, payload.get("currency", "USD"), payload.get("marketEdits", {}),
                           runner, portfolio[0].get("id"), as_of=payload.get("asOf", DATE))
    result["tradeId"] = portfolio[0].get("id")
    result["sampleId"] = sample["id"]
    result["tradeType"] = sample["tradeType"]
    return result


def safe_json(value):
    if isinstance(value, float) and not math.isfinite(value):
        return None
    if isinstance(value, dict):
        return {k: safe_json(v) for k, v in value.items()}
    if isinstance(value, list):
        return [safe_json(v) for v in value]
    return value


def register_product_routes(app, runner, lock):
    @bp.post("/api/price-product")
    def price_product():
        payload = request.get_json(silent=True) or {}
        try:
            with lock:
                return jsonify(safe_json(run_product(payload, runner)))
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 400
        except ImportError:
            return jsonify({"error": "ORE Python bindings are not installed."}), 503
        except Exception as exc:
            app.logger.exception("Product sample run failed")
            return jsonify({"error": str(exc)}), 500
    app.register_blueprint(bp)
