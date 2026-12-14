"""Local persistent MM trade book and portfolio valuation service."""
from __future__ import annotations

import json
import math
import re
import sqlite3
import xml.etree.ElementTree as ET
from collections import Counter
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

from flask import Blueprint, jsonify, request

from product_samples import DATE, catalog, edited_trade, run_portfolio, safe_json

DEFAULT_PORTFOLIOS = {"rates": "IR_1", "fx": "FX_1", "equity": "EQ_1", "structured": "STRUCT_1"}
SEEDS = [
    ("MM-IR-001", "IR_Swap_Vanilla:0"),
    ("MM-IR-002", "IR_FRA:0"),
    ("MM-FX-001", "FX_Forward:0"),
    ("MM-FX-002", "FX_Option_European:0"),
    ("MM-EQ-001", "Equity_Option_European:0"),
    ("MM-EQ-002", "Equity_Forward:0"),
    ("MM-STRUCT-001", "Scripted_BasketOption:0"),
]
bp = Blueprint("blotter", __name__)


def now():
    return datetime.now(timezone.utc).isoformat()


def portfolio_name(value):
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9 _.-]{0,63}", value.strip()):
        raise ValueError("Portfolio name must contain 1-64 letters, numbers, spaces, underscores, dots or hyphens.")
    return value.strip()


def validate_booking(payload):
    if not isinstance(payload, dict):
        raise ValueError("Expected a trade booking object.")
    fields = payload.get("fields", {})
    sample, portfolio = edited_trade(payload.get("sampleId"), payload.get("tradeId"), fields)
    trade_id = portfolio[0].get("id")
    identifier = portfolio_name(payload.get("portfolio") or ("EQ_FCN_1" if sample["tradeType"] == "CustomAutocallableFCN" else DEFAULT_PORTFOLIOS[sample["assetClass"]]))
    return trade_id, sample["id"], identifier, fields


@contextmanager
def database(path):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, timeout=15, isolation_level=None)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("""CREATE TABLE IF NOT EXISTS bookings (
            trade_id TEXT PRIMARY KEY, sample_id TEXT NOT NULL, portfolio TEXT NOT NULL,
            fields_json TEXT NOT NULL, created_at TEXT NOT NULL, updated_at TEXT NOT NULL
        )""")
        conn.execute("CREATE TABLE IF NOT EXISTS metadata (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
        conn.execute("BEGIN IMMEDIATE")
        try:
            if conn.execute("SELECT value FROM metadata WHERE key='revision'").fetchone() is None:
                current = now()
                for trade_id, sample_id in SEEDS:
                    sample = catalog().get(sample_id)
                    if sample:
                        conn.execute("INSERT OR IGNORE INTO bookings VALUES (?, ?, ?, ?, ?, ?)",
                                     (trade_id, sample_id, DEFAULT_PORTFOLIOS[sample["assetClass"]], "{}", current, current))
                conn.execute("INSERT INTO metadata VALUES ('revision', '1')")
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        yield conn
    finally:
        conn.close()


def revision(conn):
    return int(conn.execute("SELECT value FROM metadata WHERE key='revision'").fetchone()[0])


def bump_revision(conn):
    conn.execute("UPDATE metadata SET value=? WHERE key='revision'", (str(revision(conn) + 1),))


def book_row(row):
    sample = catalog()[row["sample_id"]]
    fields = json.loads(row["fields_json"])
    _, portfolio = edited_trade(row["sample_id"], row["trade_id"], fields)
    trade = portfolio[0]
    counterparty = trade.findtext("./Envelope/CounterParty", "")
    netting = trade.findtext("./Envelope/NettingSetId", "")
    currencies = []
    for tag in ("Currency", "BoughtCurrency", "SoldCurrency", "PayCcy", "PayCurrency"):
        for node in trade.findall(".//" + tag):
            value = (node.text or "").strip()
            if re.fullmatch(r"[A-Z]{3}", value) and value not in currencies:
                currencies.append(value)
    return {"tradeId": row["trade_id"], "sampleId": row["sample_id"], "portfolio": row["portfolio"],
            "assetClass": sample["assetClass"], "tradeType": sample["tradeType"], "label": sample["label"],
            "counterparty": counterparty, "nettingSet": netting,
            "contractCurrencies": currencies, "fields": fields,
            "createdAt": row["created_at"], "updatedAt": row["updated_at"]}


def get_book(conn):
    # Read the revision and rows at one SQLite snapshot.
    conn.execute("BEGIN")
    try:
        rev = revision(conn)
        records = list(conn.execute("SELECT * FROM bookings ORDER BY portfolio, trade_id"))
        previous = conn.execute("SELECT value FROM metadata WHERE key='latest_run'").fetchone()
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    rows = [book_row(row) for row in records]
    run = json.loads(previous[0]) if previous else None
    stale = bool(run and run["revision"] != rev)
    for row in rows:
        value = run["values"].get(row["tradeId"]) if run and not stale else None
        row["valuation"] = value
    if run:
        run = {k: v for k, v in run.items() if k != "values"}
        run["stale"] = stale
    portfolios = sorted(set(DEFAULT_PORTFOLIOS.values()) | {"EQ_FCN_1"} | {row["portfolio"] for row in rows})
    return {"trades": rows, "portfolios": portfolios, "run": run, "revision": rev,
            "valuationDate": run["valuationDate"] if run and not stale else DATE, "defaultPortfolios": DEFAULT_PORTFOLIOS}


def number(value):
    # ORE's null-real sentinel (~3.4e38) is not a financial value.
    return float(value) if isinstance(value, (int, float)) and math.isfinite(value) and abs(value) < 1e37 else None


def report(reports, name):
    return next((rows for key, rows in reports.items()
                 if key.lower().removesuffix(".csv") == name), [])


def valuation_values(result, trades):
    reports = result.get("reports", {})
    npvs = report(reports, "npv")
    cashflows = Counter(str(r.get("TradeId", "")) for r in report(reports, "cashflow"))
    risk_factors = Counter(str(r.get("TradeId", "")) for r in report(reports, "tradewise_risk_factors"))
    selected = {row["tradeId"] for row in trades}
    values = {}
    for row in npvs:
        trade_id = str(row.get("TradeId", ""))
        if trade_id not in selected:
            continue
        base = number(row.get("NPV(Base)"))
        local = number(row.get("NPV"))
        if str(row.get("BaseCurrency", "")) != result["reportingCurrency"]:
            base = None
        values[trade_id] = {
            "npvBase": base, "npvLocal": local, "npvCurrency": row.get("NpvCurrency") or None,
            "baseCurrency": result["reportingCurrency"], "notional": number(row.get("Notional")),
            "notionalCurrency": row.get("NotionalCurrency"), "notionalBase": number(row.get("Notional(Base)")),
            "maturity": row.get("Maturity"), "cashflowRows": cashflows[trade_id],
            "riskFactorRows": risk_factors[trade_id],
        }
    return safe_json(values)


def build_portfolio(trades):
    portfolio = ET.Element("Portfolio")
    for row in trades:
        _, source = edited_trade(row["sampleId"], row["tradeId"], row["fields"])
        trade = source[0]
        envelope = trade.find("Envelope")
        if envelope is not None:
            extras = envelope.find("AdditionalFields")
            if extras is None:
                extras = ET.SubElement(envelope, "AdditionalFields")
            tag = extras.find("portfolio_id")
            if tag is None:
                tag = ET.SubElement(extras, "portfolio_id")
            tag.text = row["portfolio"]
        portfolio.append(trade)
    return portfolio


def register_blotter_routes(app, runner, run_lock):
    app.config.setdefault("BLOTTER_DB", Path(__file__).resolve().parent / ".mm_data" / "blotter.sqlite3")

    @bp.get("/api/blotter")
    def list_bookings():
        with database(app.config["BLOTTER_DB"]) as conn:
            return jsonify(get_book(conn))

    @bp.post("/api/blotter/trades")
    def book_trade():
        try:
            payload = request.get_json(silent=True) or {}
            trade_id, sample_id, identifier, fields = validate_booking(payload)
            with database(app.config["BLOTTER_DB"]) as conn:
                conn.execute("BEGIN IMMEDIATE")
                stamp = now()
                conn.execute("INSERT INTO bookings VALUES (?, ?, ?, ?, ?, ?)",
                             (trade_id, sample_id, identifier, json.dumps(fields), stamp, stamp))
                bump_revision(conn)
                conn.commit()
            return jsonify({"tradeId": trade_id, "portfolio": identifier}), 201
        except sqlite3.IntegrityError:
            return jsonify({"error": "A trade with this ID is already booked. Enter a unique trade ID."}), 409
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 400

    @bp.patch("/api/blotter/assignment")
    def assign_portfolio():
        try:
            payload = request.get_json(silent=True) or {}
            trade_id = payload.get("tradeId")
            identifier = portfolio_name(payload.get("portfolio"))
            if not isinstance(trade_id, str):
                raise ValueError("Trade ID is required.")
            with database(app.config["BLOTTER_DB"]) as conn:
                conn.execute("BEGIN IMMEDIATE")
                existing = conn.execute("SELECT portfolio FROM bookings WHERE trade_id=?", (trade_id,)).fetchone()
                if existing is None:
                    conn.rollback()
                    return jsonify({"error": "Trade not found."}), 404
                if existing["portfolio"] != identifier:
                    conn.execute("UPDATE bookings SET portfolio=?, updated_at=? WHERE trade_id=?",
                                 (identifier, now(), trade_id))
                    bump_revision(conn)
                conn.commit()
                return jsonify(get_book(conn))
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 400

    @bp.post("/api/blotter/value")
    def value_book():
        try:
            payload = request.get_json(silent=True) or {}
            scope = payload.get("portfolio", "")
            if scope:
                scope = portfolio_name(scope)
            currency = str(payload.get("currency", "USD")).upper()
            with run_lock:
                with database(app.config["BLOTTER_DB"]) as conn:
                    book = get_book(conn)
                trades = [row for row in book["trades"] if not scope or row["portfolio"] == scope]
                if not trades:
                    raise ValueError("No trades in the selected portfolio.")
                result = run_portfolio(build_portfolio(trades), currency, payload.get("marketEdits", {}),
                                       runner, scope or "ALL_PORTFOLIOS")
                vals = valuation_values(result, trades)
                if not any(v["npvBase"] is not None for v in vals.values()):
                    raise RuntimeError("MM returned no usable reporting-currency NPV values for this portfolio.")
                run = {"runId": result["runId"], "revision": book["revision"], "portfolio": scope or None,
                       "baseCurrency": result["reportingCurrency"], "valuationDate": result.get("valuationDate", DATE),
                       "completedAt": now(), "elapsedMs": result["elapsedMs"], "tradeCount": len(trades),
                       "valuedCount": sum(v["npvBase"] is not None for v in vals.values()),
                       "marketOverrideCount": len(payload.get("marketEdits", {})),
                       "reportRowCounts": {k: len(v) for k, v in result["reports"].items()},
                       "values": vals}
                with database(app.config["BLOTTER_DB"]) as conn:
                    conn.execute("BEGIN IMMEDIATE")
                    if revision(conn) != book["revision"]:
                        conn.rollback()
                        return jsonify({"error": "Trade book changed during valuation. Please run again."}), 409
                    conn.execute("INSERT OR REPLACE INTO metadata VALUES ('latest_run', ?)",
                                 (json.dumps(run, allow_nan=False),))
                    conn.commit()
                    return jsonify(get_book(conn))
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 400
        except ImportError:
            return jsonify({"error": "MM pricing bindings are not installed."}), 503
        except Exception as exc:
            app.logger.exception("Portfolio valuation failed")
            return jsonify({"error": str(exc)}), 500

    app.register_blueprint(bp)
