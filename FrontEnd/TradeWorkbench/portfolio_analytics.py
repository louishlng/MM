"""MM portfolio risk: explicit historical quote shocks, actual ORE revaluation."""
from __future__ import annotations

import hashlib
import json
import math
import re
import threading
import uuid
from datetime import date
from functools import lru_cache
from pathlib import Path

from flask import Blueprint, jsonify, request
from archive_store import sync_archive

from blotter import build_portfolio, database, get_book, now, number, portfolio_name, revision, valuation_values
from product_samples import DATE, market_date, run_portfolio, snapshot

bp = Blueprint("portfolio_analytics", __name__)
BUCKETS = ("0-1Y", "1-3Y", "3-5Y", "5-10Y", "10Y+")
RATE_FAMILIES = {"IR_SWAP", "MM", "FRA", "IMM_FRA", "ZERO"}
MODES = {"overview", "rates", "vega", "scenario"}
JOB_LOCK = threading.Lock()
JOBS = {}
MAX_JOBS = 16


def tenor_years(value, as_of=DATE):
    m = re.fullmatch(r"(\d+(?:\.\d+)?)([DWMY])", value.upper())
    if m:
        return float(m[1]) / {"D": 365.25, "W": 52.1775, "M": 12, "Y": 1}[m[2]]
    try:
        return (date.fromisoformat(value) - date.fromisoformat(as_of)).days / 365.25
    except ValueError:
        return None


def band(years):
    if years is None or years < 0:
        return None
    return BUCKETS[0 if years <= 1 else 1 if years <= 3 else 2 if years <= 5 else 3 if years <= 10 else 4]


@lru_cache(maxsize=1)
def quote_info(as_of=DATE):
    result = []
    for _, label, raw in snapshot(as_of):
        p = label.split("/")
        family = p[0]
        kind = p[1] if len(p) > 1 else ""
        rate_ccy = p[2] if len(p) > 2 and family in RATE_FAMILIES and kind == "RATE" else ""
        rate_years = tenor_years(p[-1], as_of) if rate_ccy else None
        if family == "FRA" and len(p) >= 5:
            a, b = tenor_years(p[-2], as_of), tenor_years(p[-1], as_of)
            rate_years = a + b if a is not None and b is not None else None
        vol_index = {"SWAPTION": 3, "CAPFLOOR": 3, "FX_OPTION": 4, "EQUITY_OPTION": 4,
                     "COMMODITY_OPTION": 4, "INDEX_CDS_OPTION": 5, "BOND_OPTION": 3,
                     "YY_INFLATIONCAPFLOOR": 3, "ZC_INFLATIONCAPFLOOR": 3}.get(family)
        expiry = tenor_years(p[vol_index]) if vol_index is not None and len(p) > vol_index else None
        try:
            value = float(raw)
        except ValueError:
            value = None
        result.append({"parts": p, "family": family, "kind": kind, "rateCcy": rate_ccy, "rateBand": band(rate_years),
                       "volBand": band(expiry), "value": value})
    return result


def normalize_edits(edits):
    if not isinstance(edits, dict):
        raise ValueError("Market overrides must be an object.")
    result = {}
    rows = quote_info()
    for k, v in edits.items():
        if not isinstance(k, str) or not k.isdigit() or not 0 <= int(k) < len(rows):
            raise ValueError("Unknown market quote.")
        value = float(str(v).replace(",", ""))
        if not math.isfinite(value):
            raise ValueError("Market override must be finite.")
        result[str(int(k))] = format(value, ".17g")
    return result


def signature(edits):
    return hashlib.sha256(json.dumps(edits, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def apply_shocks(edits, factors, as_of=DATE):
    """Bump native input quotes. USD strength uses consistent spot/forward-point scaling."""
    result = dict(edits)
    touched = 0
    for i, q in enumerate(quote_info(as_of)):
        if q["value"] is None:
            continue
        value = float(edits.get(str(i), q["value"]))
        change = value
        f, k, p = q["family"], q["kind"], q["parts"]
        for spec in factors:
            size = spec["size"]
            if not size:
                continue
            kind = spec["kind"]
            if kind == "equity" and f in {"EQUITY", "EQUITY_FWD"} and k == "PRICE":
                change *= 1 + size / 100
            elif kind == "rates" and q["rateCcy"] and (not spec.get("ccy") or spec["ccy"] == q["rateCcy"]) and (not spec.get("bucket") or spec["bucket"] == q["rateBand"]):
                change += size / 10000
            elif kind == "credit" and f == "CDS" and k == "CREDIT_SPREAD":
                change += size / 10000
            elif kind == "fx" and f in {"FX", "FXFWD"} and k == "RATE" and len(p) > 3:
                if p[2] == "USD" and p[3] != "USD":
                    change *= 1 + size / 100
                elif p[3] == "USD" and p[2] != "USD":
                    change /= 1 + size / 100
            elif kind in {"logvol", "normalvol"} and k == ("RATE_LNVOL" if kind == "logvol" else "RATE_NVOL") and (not spec.get("bucket") or q["volBand"] == spec["bucket"]):
                change += size / (100 if kind == "logvol" else 10000)
        if change != value:
            if not math.isfinite(change):
                raise ValueError("A shock produced a non-finite market quote.")
            result[str(i)] = format(change, ".17g")
            touched += 1
    return result, touched


def actual_npvs(result, trades):
    values = valuation_values(result, trades)
    return {r["tradeId"]: values.get(r["tradeId"], {}).get("npvBase") for r in trades}


def diff(base, stressed, tid):
    b = base.get(tid)
    s = stressed.get(tid) if stressed else None
    return s - b if number(s) is not None and number(b) is not None else None


def strict_sum(values):
    values = list(values)
    return sum(values) if values and all(number(v) is not None for v in values) else None


def finite_scenario(payload):
    limits = {"equity": (-50, 30), "rates": (-200, 300), "credit": (-100, 400), "fx": (-15, 15)}
    values = {}
    raw = payload.get("scenario", {})
    if not isinstance(raw, dict):
        raise ValueError("Scenario must be an object.")
    for k, (lo, hi) in limits.items():
        v = float(raw.get(k, 0))
        if not math.isfinite(v) or not lo <= v <= hi:
            raise ValueError(f"Scenario {k} must be between {lo} and {hi}.")
        values[k] = v
    return values


def shock_steps(mode, payload):
    if mode == "overview":
        return [
            ("equityUp", "Equity +1%", [{"kind": "equity", "size": 1}]),
            ("equityDown", "Equity -1%", [{"kind": "equity", "size": -1}]),
            ("dv01", "Rates +1bp", [{"kind": "rates", "size": 1}]),
            ("cs01", "CDS spreads +1bp", [{"kind": "credit", "size": 1}]),
            ("fxa", "USD strength +1%", [{"kind": "fx", "size": 1}]),
            ("vega", "Lognormal vol +1 point", [{"kind": "logvol", "size": 1}]),
            ("normalVega", "Normal vol +1bp", [{"kind": "normalvol", "size": 1}]),
        ], {}
    if mode == "rates":
        currencies = payload.get("currencies", ["USD", "EUR"])
        known = {q["rateCcy"] for q in quote_info() if q["rateCcy"]}
        if not isinstance(currencies, list) or not 1 <= len(currencies) <= 4 or any(x not in known for x in currencies):
            raise ValueError("Choose 1 to 4 supported rate quote currencies.")
        currencies = list(dict.fromkeys(currencies))
        return [(ccy + "/" + b, ccy + " " + b + " +1bp", [{"kind": "rates", "size": 1, "ccy": ccy, "bucket": b}])
                for ccy in currencies for b in BUCKETS], {"currencies": currencies}
    if mode == "vega":
        kind = payload.get("volKind", "logvol")
        if kind not in {"logvol", "normalvol"}:
            raise ValueError("Choose lognormal or normal volatility.")
        return [(b, b + " volatility shift", [{"kind": kind, "size": 1, "bucket": b}]) for b in BUCKETS], {"volKind": kind}
    if mode == "scenario":
        factors = finite_scenario(payload)
        specs = [{"kind": k, "size": v} for k, v in factors.items()]
        return [(k, k.upper() + " isolated", [{"kind": k, "size": v}]) for k, v in factors.items()] + [
            ("combined", "Combined scenario revaluation", specs)], {"scenario": factors}
    raise ValueError("Unknown analytics mode.")


def update_job(job_id, **values):
    with JOB_LOCK:
        JOBS[job_id].update(values)


def do_risk(app, runner, run_lock, job_id, payload, mode, steps, settings):
    try:
        with app.app_context(), run_lock:
            currency = str(payload.get("currency", "USD")).upper()
            if not re.fullmatch(r"[A-Z]{3}", currency):
                raise ValueError("Choose a three-letter reporting currency.")
            scope = payload.get("portfolio", "")
            if scope:
                scope = portfolio_name(scope)
            as_of = market_date(payload.get("asOf", DATE))
            edits = normalize_edits(payload.get("marketEdits", {}))
            with database(app.config["BLOTTER_DB"]) as conn:
                book = get_book(conn)
            trades = [row for row in book["trades"] if not scope or row["portfolio"] == scope]
            if not trades:
                raise ValueError("No trades in selected portfolio.")
            if any(t["tradeType"] == "CustomAutocallableFCN" for t in trades):
                raise ValueError("Custom FCN uses separate market inputs. Select a non-FCN portfolio for ORE quote-bump risk; custom FCN portfolio risk is not yet supported.")
            portfolio = build_portfolio(trades)
            update_job(job_id, step="Base portfolio valuation", done=0)
            base_result = run_portfolio(portfolio, currency, edits, runner, "RISK_BASE", npv_only=True, as_of=as_of)
            base_values = valuation_values(base_result, trades)
            base = {r["tradeId"]: base_values.get(r["tradeId"], {}).get("npvBase") for r in trades}
            if not any(number(v) is not None for v in base.values()):
                raise RuntimeError("No valid base-currency NPVs were returned.")
            results, diagnostics = {}, []
            update_job(job_id, done=1)
            for i, (key, label, specs) in enumerate(steps, 1):
                update_job(job_id, step=label, done=i)
                shocked, count = apply_shocks(edits, specs, as_of)
                try:
                    if all(s["size"] == 0 for s in specs):
                        vals = base
                    elif not count:
                        vals = {}
                        diagnostics.append({"step": key, "label": label, "quoteCount": 0, "status": "unavailable", "message": "No eligible quotes in this bucket."})
                        results[key] = vals
                        continue
                    else:
                        repriced = run_portfolio(portfolio, currency, shocked, runner, "RISK_" + key, npv_only=True, as_of=as_of)
                        vals = actual_npvs(repriced, trades)
                    diagnostics.append({"step": key, "label": label, "quoteCount": count, "status": "ok",
                                        "valuedTrades": sum(number(v) is not None for v in vals.values())})
                    results[key] = vals
                except Exception as exc:
                    app.logger.warning("Portfolio shock failed: %s", label, exc_info=True)
                    results[key] = {}
                    diagnostics.append({"step": key, "label": label, "quoteCount": count, "status": "failed", "message": str(exc)[:500]})
            data = {"mode": mode, "runId": job_id, "revision": book["revision"], "portfolio": scope or None,
                    "baseCurrency": currency, "valuationDate": as_of, "completedAt": now(),
                    "marketSignature": signature(edits), "marketOverrideCount": len(edits), "marketEdits": edits,
                    "settings": settings, "diagnostics": diagnostics, "trades": []}
            for trade in trades:
                tid = trade["tradeId"]
                row = {k: trade[k] for k in ("tradeId", "portfolio", "assetClass", "tradeType", "label", "counterparty", "nettingSet", "contractCurrencies")}
                row["baseNpv"] = base.get(tid)
                row["npvCurrency"] = base_values.get(tid, {}).get("npvCurrency")
                if mode == "overview":
                    u, d = diff(base, results["equityUp"], tid), diff(base, results["equityDown"], tid)
                    row.update({"delta": (u-d)/2 if u is not None and d is not None else None,
                                "gamma": u+d if u is not None and d is not None else None,
                                "theta": None, **{k: diff(base, results[k], tid) for k in ("dv01", "cs01", "fxa", "vega", "normalVega")}})
                elif mode == "scenario":
                    for key in ("equity", "rates", "credit", "fx"):
                        row[key] = diff(base, results[key], tid)
                    row["scenarioNpv"] = results["combined"].get(tid)
                    row["pnl"] = diff(base, results["combined"], tid)
                    isolated = strict_sum(row[k] for k in ("equity", "rates", "credit", "fx"))
                    row["interaction"] = row["pnl"] - isolated if row["pnl"] is not None and isolated is not None else None
                else:
                    row["buckets"] = {key: diff(base, results[key], tid) for key, _, _ in steps}
                data["trades"].append(row)
            with database(app.config["BLOTTER_DB"]) as conn:
                conn.execute("BEGIN IMMEDIATE")
                if revision(conn) != book["revision"]:
                    conn.rollback()
                    raise RuntimeError("Trade book changed during risk calculation. Run again.")
                conn.execute("INSERT OR REPLACE INTO metadata VALUES (?, ?)", ("risk_" + mode, json.dumps(data, allow_nan=False)))
                conn.commit()
            sync_archive(app)
            update_job(job_id, state="complete", step="Completed", done=len(steps)+1, result=data)
    except Exception as exc:
        app.logger.exception("Portfolio risk run failed")
        update_job(job_id, state="failed", step="Failed", error=str(exc))


def register_risk_routes(app, runner, run_lock):
    @bp.get("/api/portfolio-risk/config")
    def config():
        currencies = sorted({q["rateCcy"] for q in quote_info() if q["rateCcy"] and q["rateBand"]})
        return jsonify({"currencies": currencies, "buckets": BUCKETS})

    @bp.get("/api/portfolio-risk/results")
    def saved_results():
        with database(app.config["BLOTTER_DB"]) as conn:
            rev = revision(conn)
            results = {}
            for mode in MODES:
                row = conn.execute("SELECT value FROM metadata WHERE key=?", ("risk_" + mode,)).fetchone()
                if row:
                    data = json.loads(row[0])
                    data["stale"] = data["revision"] != rev
                    results[mode] = data
                elif rev == 1:
                    # The untouched seven-deal demonstration book may show verified archived output.
                    path = Path(__file__).resolve().parent / "sample_reports" / ("portfolio_risk_" + mode + ".json")
                    if path.is_file():
                        data = json.loads(path.read_text(encoding="utf-8"))
                        ids = {r[0] for r in conn.execute("SELECT trade_id FROM bookings")}
                        if data["revision"] == rev and {r["tradeId"] for r in data["trades"]} == ids:
                            data["reference"] = True
                            data["stale"] = False
                            data.setdefault("marketEdits", {})
                            results[mode] = data
            return jsonify({"revision": rev, "results": results})

    @bp.post("/api/portfolio-risk/run")
    def start():
        try:
            payload = request.get_json(silent=True) or {}
            mode = payload.get("mode")
            steps, settings = shock_steps(mode, payload)
            normalize_edits(payload.get("marketEdits", {}))
            with JOB_LOCK:
                if any(v["state"] == "running" for v in JOBS.values()):
                    return jsonify({"error": "A portfolio risk calculation is already running."}), 409
                for key in list(JOBS)[:-MAX_JOBS+1]:
                    JOBS.pop(key, None)
                job_id = str(uuid.uuid4())
                JOBS[job_id] = {"jobId": job_id, "state": "running", "mode": mode, "step": "Waiting for pricing engine",
                                "done": 0, "total": len(steps)+1}
            threading.Thread(target=do_risk, args=(app, runner, run_lock, job_id, payload, mode, steps, settings), daemon=True).start()
            return jsonify({"jobId": job_id, "state": "running"}), 202
        except (ValueError, TypeError) as exc:
            return jsonify({"error": str(exc)}), 400

    @bp.get("/api/portfolio-risk/job/<job_id>")
    def job(job_id):
        with JOB_LOCK:
            result = JOBS.get(job_id)
            if result is None:
                return jsonify({"error": "Risk job not found."}), 404
            return jsonify(dict(result))

    app.register_blueprint(bp)
