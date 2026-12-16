"""Local DuckDB archive for MM. SQLite remains the transactional workbench."""
from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import math
import sqlite3
import threading
import xml.etree.ElementTree as ET
import zlib
from contextlib import closing, contextmanager
from datetime import date
from pathlib import Path

DEFAULT_PATH = Path(__file__).with_name(".mm_data") / "mm.duckdb"
LOCK = threading.RLock()
DDL = """
CREATE SCHEMA IF NOT EXISTS inputs;
CREATE SCHEMA IF NOT EXISTS models;
CREATE SCHEMA IF NOT EXISTS market;
CREATE SCHEMA IF NOT EXISTS results;
CREATE TABLE IF NOT EXISTS inputs.trade_versions (
    trade_id VARCHAR, updated_at VARCHAR, portfolio VARCHAR NOT NULL,
    product_id VARCHAR NOT NULL, fields JSON NOT NULL,
    PRIMARY KEY (trade_id, updated_at)
);
CREATE TABLE IF NOT EXISTS inputs.portfolios (
    portfolio_id VARCHAR PRIMARY KEY, xml_text VARCHAR NOT NULL
);
CREATE TABLE IF NOT EXISTS models.configurations (
    configuration_id VARCHAR PRIMARY KEY, engine VARCHAR NOT NULL, manifest JSON NOT NULL
);
CREATE TABLE IF NOT EXISTS models.files (
    file_id VARCHAR PRIMARY KEY, original_text VARCHAR NOT NULL
);
CREATE TABLE IF NOT EXISTS market.snapshots (
    snapshot_id VARCHAR PRIMARY KEY, as_of DATE, source VARCHAR NOT NULL, metadata JSON NOT NULL
);
CREATE TABLE IF NOT EXISTS market.observations (
    snapshot_id VARCHAR, observation_type VARCHAR, ordinal INTEGER,
    observation_date DATE, identifier VARCHAR NOT NULL,
    numeric_value DOUBLE, raw_value VARCHAR NOT NULL,
    PRIMARY KEY (snapshot_id, observation_type, ordinal)
);
CREATE TABLE IF NOT EXISTS results.ore_runs (
    run_id VARCHAR PRIMARY KEY, as_of DATE NOT NULL, trade_or_scope VARCHAR,
    portfolio_id VARCHAR, configuration_id VARCHAR NOT NULL,
    snapshot_id VARCHAR NOT NULL, elapsed_ms INTEGER NOT NULL,
    archived_at TIMESTAMPTZ DEFAULT current_timestamp
);
CREATE TABLE IF NOT EXISTS results.ore_reports (
    run_id VARCHAR, report_name VARCHAR, row_count INTEGER NOT NULL, report_rows JSON NOT NULL,
    PRIMARY KEY (run_id, report_name)
);
CREATE TABLE IF NOT EXISTS results.saved_objects (
    object_type VARCHAR, object_id VARCHAR, as_of DATE, payload JSON NOT NULL,
    archived_at TIMESTAMPTZ DEFAULT current_timestamp,
    PRIMARY KEY (object_type, object_id)
);
"""
CONTROL_OBJECTS = {
    "captures": "payload", "market_captures": "record", "scenarios": "record",
    "pnl_runs": "record", "stress_runs": "record", "ccr_runs": "record",
    "structured_runs": "payload", "institution_records": "payload",
    "lifecycle_records": "payload",
}
WRITE_ROUTES = {
    "/api/blotter/demo", "/api/blotter/trades", "/api/blotter/assignment", "/api/blotter/value",
    "/api/control/capture", "/api/governance/market", "/api/governance/ipv",
    "/api/governance/pnl", "/api/governance/reconcile", "/api/governance/calibration",
    "/api/stress/scenario", "/api/ccr/current", "/api/ccr/exposure", "/api/ccr/liquidity",
    "/api/structured/price", "/api/structured/surface", "/api/institution/capital",
    "/api/institution/validation", "/api/institution/model-review",
}



def json_text(value):
    def clean(item):
        if isinstance(item, float) and not math.isfinite(item):
            return None
        if isinstance(item, dict):
            return {key: clean(val) for key, val in item.items()}
        if isinstance(item, (list, tuple)):
            return [clean(val) for val in item]
        return item
    return json.dumps(clean(value), ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)


def content_id(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def date_or_none(value):
    if isinstance(value, str):
        try:
            return date.fromisoformat(value).isoformat()
        except ValueError:
            pass
    return None


@contextmanager
def connection(path):
    import duckdb

    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    # One writer process per local archive. Serialize Flask worker threads.
    with LOCK, closing(duckdb.connect(str(target))) as conn:
        conn.execute("BEGIN TRANSACTION")
        try:
            conn.execute(DDL)
            yield conn
            conn.execute("COMMIT")
        except Exception:
            conn.execute("ROLLBACK")
            raise


def observations(text):
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        # Products uses CSV. The single-deal ORE template also accepts space-separated input.
        fields = next(csv.reader([line])) if "," in line else line.split(maxsplit=2)
        if len(fields) == 3:
            yield tuple(item.strip() for item in fields)


def store_market(conn, snapshot_id, as_of, source, groups, metadata):
    if conn.execute("SELECT 1 FROM market.snapshots WHERE snapshot_id=?", [snapshot_id]).fetchone():
        return
    conn.execute("INSERT INTO market.snapshots VALUES (?, ?, ?, ?)",
                 [snapshot_id, date_or_none(as_of), source, json_text(metadata)])
    for kind, rows in groups.items():
        batch = []
        for ordinal, (day, identifier, value) in enumerate(rows):
            try:
                number = float(value)
                number = number if math.isfinite(number) else None
            except (ValueError, TypeError):
                number = None
            batch.append([snapshot_id, kind, ordinal, date_or_none(day), identifier, number, str(value)])
        if batch:
            # Chunked multi-row INSERT avoids one DB round trip per quote.
            for start in range(0, len(batch), 1000):
                chunk = batch[start:start + 1000]
                placeholders = ",".join(["(?,?,?,?,?,?,?)"] * len(chunk))
                conn.execute("INSERT INTO market.observations VALUES " + placeholders,
                             [item for row in chunk for item in row])


def archive_ore(path, input_dir, result):
    root = input_dir.resolve()
    staged_root = next((parent for parent in root.parents if parent.name == "Examples"), root)
    config = ET.parse(root / "ore.xml").getroot()

    def read_input(name):
        if not name:
            return None
        file = (root / name).resolve()
        if file.is_relative_to(staged_root) and file.is_file():
            return file.read_text(encoding="utf-8-sig")
        return None

    def setup(name):
        return config.findtext(f"./Setup/Parameter[@name='{name}']")

    portfolio_name = setup("portfolioFile") or "portfolio.xml"
    portfolio = read_input(portfolio_name)
    model_files = {}
    for file in root.glob("*.xml"):
        if file.name not in ("ore.xml", portfolio_name):
            model_files[file.name] = read_input(file.name)
    for node in config.findall(".//Parameter"):
        name = (node.text or "").strip()
        if name not in (portfolio_name, "ore.xml") and (name.lower().endswith(".xml") or node.get("name") == "crif"):
            raw = read_input(name)
            if raw is not None:
                model_files[name] = raw
    for field in ("inputPath", "outputPath"):
        for node in config.findall(f"./Setup/Parameter[@name='{field}']"):
            node.text = "Input" if field == "inputPath" else "Output"
    model_files["ore.xml"] = ET.tostring(config, encoding="unicode")
    file_hashes = {name: content_id(raw) for name, raw in model_files.items() if raw is not None}
    configuration_id = content_id(json_text(file_hashes))
    market_files = {}
    for kind, field, choices in (
        ("quote", "marketDataFile", ("marketdata.csv", "market.txt")),
        ("fixing", "fixingDataFile", ("fixings.csv", "fixings.txt")),
    ):
        configured = setup(field)
        for name in (configured,) if configured else choices:
            raw = read_input(name)
            if raw is not None:
                market_files[kind] = raw
                break
    portfolio_id = content_id(portfolio) if portfolio is not None else None
    as_of = result["valuationDate"]
    snapshot_id = content_id(json_text({"date": as_of, "input": market_files}))
    with connection(path) as db:
        if portfolio_id is not None:
            db.execute("INSERT OR IGNORE INTO inputs.portfolios VALUES (?, ?)", [portfolio_id, portfolio])
        db.execute("INSERT OR IGNORE INTO models.configurations VALUES (?, 'ORE', ?)",
                   [configuration_id, json_text(file_hashes)])
        for name, sha in file_hashes.items():
            db.execute("INSERT OR IGNORE INTO models.files VALUES (?, ?)", [sha, model_files[name]])
        store_market(db, snapshot_id, as_of, "Effective ORE run inputs",
                     {kind: observations(raw) for kind, raw in market_files.items()}, {})
        db.execute("""INSERT OR IGNORE INTO results.ore_runs
            (run_id, as_of, trade_or_scope, portfolio_id, configuration_id, snapshot_id, elapsed_ms)
            VALUES (?, ?, ?, ?, ?, ?, ?)""",
                   [result["runId"], date_or_none(as_of), result.get("tradeId"), portfolio_id,
                    configuration_id, snapshot_id, result["elapsedMs"]])
        for name, rows in result["reports"].items():
            db.execute("INSERT OR IGNORE INTO results.ore_reports VALUES (?, ?, ?, ?)",
                       [result["runId"], name, len(rows), json_text(rows)])


def save_object(conn, kind, identifier, data):
    header = data.get("summary")
    header = header if isinstance(header, dict) else {}
    as_of = next((parsed for raw in (data.get("valuationDate"), data.get("asOf"), data.get("date"),
                                    header.get("valuationDate"), header.get("asOf"))
                  if (parsed := date_or_none(raw))), None)
    conn.execute("""INSERT OR IGNORE INTO results.saved_objects
        (object_type, object_id, as_of, payload) VALUES (?, ?, ?, ?)""",
                 [kind, identifier, as_of, json_text(data)])


@contextmanager
def sqlite_source(path):
    target = Path(path).resolve()
    if not target.is_file():
        yield None
        return
    with closing(sqlite3.connect(target.as_uri() + "?mode=ro", uri=True, timeout=10)) as conn:
        yield conn


def table_names(conn):
    return {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")} if conn else set()


def import_book(db, source):
    present = table_names(source)
    if "bookings" in present:
        trades = list(source.execute("SELECT trade_id,updated_at,portfolio,sample_id,fields_json FROM bookings"))
        if trades:
            db.executemany("INSERT OR IGNORE INTO inputs.trade_versions VALUES (?, ?, ?, ?, ?)", trades)
    if "metadata" in present:
        for key, raw in source.execute("SELECT key,value FROM metadata"):
            if key == "latest_run" or key.startswith(("latest_run:", "risk_", "advanced_")):
                data = json.loads(raw)
                save_object(db, key.split(":")[0], data.get("runId") or content_id(raw), data)


def import_control(db, source):
    available = table_names(source)
    if "market_data" in available:
        known = {r[0] for r in db.execute("SELECT snapshot_id FROM market.snapshots").fetchall()}
        for identifier, in source.execute("SELECT id FROM market_data"):
            if identifier in known:
                continue
            record = json.loads(zlib.decompress(source.execute("SELECT payload FROM market_data WHERE id=?", [identifier]).fetchone()[0]))
            metadata = {k: v for k, v in record.items() if k != "rows"}
            store_market(db, identifier, record.get("asOf"), record.get("source") or "Saved market",
                         {"quote": record.get("rows", [])}, metadata)
    for table, column in CONTROL_OBJECTS.items():
        if table not in available:
            continue
        known = {r[0] for r in db.execute("SELECT object_id FROM results.saved_objects WHERE object_type=?", [table]).fetchall()}
        for identifier, in source.execute(f"SELECT id FROM {table}"):  # Fixed table allowlist.
            if identifier in known:
                continue
            raw = source.execute(f"SELECT {column} FROM {table} WHERE id=?", [identifier]).fetchone()[0]
            save_object(db, table, identifier, json.loads(zlib.decompress(raw) if isinstance(raw, bytes) else raw))


def backfill(path, book_path, control_path):
    with connection(path) as db, sqlite_source(book_path) as book, sqlite_source(control_path) as control:
        import_book(db, book)
        import_control(db, control)


def protect(app, operation, *args):
    try:
        operation(app.config["MM_ARCHIVE_DB"], *args)
        app.config["MM_ARCHIVE_STATUS"] = "ready"
    except ModuleNotFoundError as exc:
        if exc.name != "duckdb":
            app.config["MM_ARCHIVE_STATUS"] = "error"
            app.logger.exception("MM DuckDB archive failed")
        elif app.config.get("MM_ARCHIVE_STATUS") != "dependency_missing":
            app.config["MM_ARCHIVE_STATUS"] = "dependency_missing"
            app.logger.warning("MM DuckDB archive disabled. Install requirements-archive.txt.")
    except Exception:
        app.config["MM_ARCHIVE_STATUS"] = "error"
        # SQLite commits and pricing results remain valid and can be backfilled later.
        app.logger.exception("MM DuckDB archive failed")


def sync_archive(app):
    protect(app, backfill, app.config["BLOTTER_DB"], app.config["CONTROL_DB"])


def archive_sample_markets(path):
    from product_samples import INPUT, MARKET_DATES, market_source, snapshot

    fixing_file = INPUT / "fixings.csv"
    fixing_text = fixing_file.read_text(encoding="utf-8-sig") if fixing_file.is_file() else ""
    with connection(path) as db:
        for as_of in MARKET_DATES:
            rows = snapshot(as_of)
            identifier = content_id(json_text({"source": "MM sample", "asOf": as_of, "quotes": rows, "fixings": fixing_text}))
            store_market(db, identifier, as_of, market_source(as_of),
                         {"quote": rows, "fixing": observations(fixing_text)}, {"sample": True})


def add_fcn(path, data):
    with connection(path) as db:
        save_object(db, "fcn_price", data["runId"], data)


def register_archive(app):
    import os
    from flask import request

    app.config.setdefault("MM_ARCHIVE_DB", Path(os.environ.get("MM_ARCHIVE_DB", DEFAULT_PATH)))

    @app.after_request
    def sync_on_write(response):
        if response.status_code >= 300:
            return response
        route = request.path
        if request.method == "POST" and route == "/api/price-product":
            params = request.get_json(silent=True) or {}
            data = response.get_json(silent=True) or {}
            if data.get("tradeType") == "CustomAutocallableFCN" and data.get("runId"):
                data["replayInput"] = {key: params[key] for key in ("sampleId", "tradeId", "fields", "currency") if key in params}
                protect(app, add_fcn, data)
        elif (request.method in ("POST", "PATCH") and (route in WRITE_ROUTES or route.endswith(("/fixing", "/confirm")))):
            sync_archive(app)
        return response


def main():
    parser = argparse.ArgumentParser(description="Create or backfill MM's local DuckDB archive.")
    parser.add_argument("--archive", type=Path, default=DEFAULT_PATH)
    parser.add_argument("--book", type=Path, default=DEFAULT_PATH.with_name("blotter.sqlite3"))
    parser.add_argument("--control", type=Path, default=DEFAULT_PATH.with_name("risk_control.sqlite3"))
    args = parser.parse_args()
    backfill(args.archive, args.book, args.control)
    print(args.archive.resolve())


if __name__ == "__main__":
    main()
