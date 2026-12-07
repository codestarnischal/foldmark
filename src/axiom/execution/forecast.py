"""E3 forecast records: point-in-time predictive distributions, stored and later scored.

Model ``fixture-empirical-v1`` is an illustrative model for the SYNTHETIC fixture. It has passed no
preregistered validation and drives no orders: it is on neither policy allowlist
(``policy.MODEL_ALLOWLIST``), so it only feeds what the app displays. It is deliberately simple and
fully specified so that every record can be recomputed from the fixture and checked byte for byte:

* Inputs: the last 21 closes visible at ``as_of`` (``available_at <= as_of``), i.e. 20 simple
  daily returns r_1..r_20. Fewer closes, or a last close more than ``max_age`` sessions old,
  produce no forecast (status INSUFFICIENT_HISTORY or STALE), never an imputed one.
* Location: expected gross return over h sessions = 0.1 x (trailing 20-session return) x h / 20.
  For h = 20 this equals the scan's ``fixture-momentum-v1`` expected return.
* Scale: sd_h = sqrt(h) x max(sd(r), 0.005), sd with ddof = 1. The 0.5%/session floor stops a flat
  synthetic path from producing a zero-width (falsely certain) interval; ``sd_floor_applied``
  records when it binds.
* Distribution: Normal(mean, sd_h) on the h-session simple return. Quantiles at 5, 10, 25, 50,
  75, 90 and 95% use fixed z constants. Expected net = gross - round-trip spread/slippage - two
  FX fees for a foreign-currency instrument.

Scoring happens once the outcome exists: the close of session ``session + h``, read from bars
available by that session's decision time. Scores record the realised return, z, PIT, mean
pinball loss over the stored quantiles and 80%/90% interval hits. A missing outcome is recorded
as NO_OUTCOME (coverage), not dropped.

All arithmetic is Decimal; the only float use is the normal CDF for the PIT, rounded to 6 places.
"""

from __future__ import annotations

import hashlib
import json
import math
import sqlite3
from collections.abc import Iterable
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

from axiom.execution.engine import BPS, PracticeEngine
from axiom.execution.fixtures import decision_time

MODEL_ID = "fixture-empirical-v1"
MODEL_VERSION = 1
HORIZONS = (1, 5, 20)
WINDOW = 20
SHRINK = Decimal("0.1")
SD_FLOOR = Decimal("0.005")
Q = Decimal("0.000001")
# Standard normal quantiles (Acklam/Wichura reference values, 7 d.p.).
Z = {
    "0.05": Decimal("-1.6448536"),
    "0.10": Decimal("-1.2815516"),
    "0.25": Decimal("-0.6744898"),
    "0.50": Decimal("0"),
    "0.75": Decimal("0.6744898"),
    "0.90": Decimal("1.2815516"),
    "0.95": Decimal("1.6448536"),
}
UNIVERSE = [
    "syn:us-broad",
    "syn:ca-broad",
    "syn:alpha",
    "syn:beta",
    "syn:gamma",
    "syn:delta",
    "syn:thin",
    "syn:omega",
]
NOTE = "Illustrative SYNTHETIC-fixture model: not validated, drives no orders, not advice."


def _canon(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"))


def _sha(s: str) -> str:
    return hashlib.sha256(s.encode()).hexdigest()


def forecast_id(instrument_id: str, as_of: datetime, horizon: int) -> str:
    key = f"{MODEL_ID}|{MODEL_VERSION}|{instrument_id}|{as_of.isoformat()}|{horizon}"
    return "fc-" + _sha(key)[:16]


def _q(x: Decimal) -> str:
    return str(x.quantize(Q))


def compute(
    engine: PracticeEngine, session: int, instruments: Iterable[str] = UNIVERSE
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Forecast records and per-instrument coverage rows at session ``session``'s decision time."""
    m = engine.market
    as_of = decision_time(m.session_dates[session])
    records: list[dict[str, Any]] = []
    coverage: list[dict[str, Any]] = []
    for iid in instruments:
        ins = m.instruments.get(iid)
        if ins is None:
            coverage.append(
                {"instrument_id": iid, "status": "UNKNOWN", "reason": "not in instrument master"}
            )
            continue
        hist = m.history(iid, as_of)
        if not hist:
            coverage.append(
                {"instrument_id": iid, "status": "UNAVAILABLE", "reason": "no observations"}
            )
            continue
        last = hist[-1]
        age = m.sessions_old(last.session_date, as_of)
        if age > engine.limits.max_quote_age_sessions:
            coverage.append(
                {
                    "instrument_id": iid,
                    "status": "STALE",
                    "reason": f"last observation {age} sessions old",
                }
            )
            continue
        if len(hist) <= WINDOW:
            coverage.append(
                {
                    "instrument_id": iid,
                    "status": "INSUFFICIENT_HISTORY",
                    "reason": f"{len(hist)} closes",
                }
            )
            continue
        window = hist[-(WINDOW + 1) :]
        closes = [b.close for b in window]
        rets = [closes[i] / closes[i - 1] - 1 for i in range(1, len(closes))]
        mean_r = sum(rets, Decimal(0)) / len(rets)
        var = sum(((r - mean_r) ** 2 for r in rets), Decimal(0)) / (len(rets) - 1)
        sd_raw = var.sqrt()
        trailing = closes[-1] / closes[0] - 1
        cost = 2 * engine.costs.side_cost_bps(ins.asset_class) * BPS
        if ins.currency.value != "CAD":
            cost += 2 * engine.costs.fx_fee_rate
        digest = _sha("|".join(f"{b.session_date.isoformat()}:{b.close}" for b in window))
        coverage.append({"instrument_id": iid, "status": "FORECAST", "reason": ""})
        for h in HORIZONS:
            gross = SHRINK * trailing * Decimal(h) / Decimal(WINDOW)
            sd = Decimal(h).sqrt() * max(sd_raw, SD_FLOOR)
            qs = {k: gross + z * sd for k, z in Z.items()}
            mat = session + h
            rec = {
                "forecast_id": forecast_id(iid, as_of, h),
                "model_id": MODEL_ID,
                "model_version": MODEL_VERSION,
                "instrument_id": iid,
                "currency": ins.currency.value,
                "as_of": as_of.isoformat(),
                "session": session,
                "horizon_sessions": h,
                "maturity_session": mat if mat < len(m.session_dates) else None,
                "inputs": {
                    "first_date": window[0].session_date.isoformat(),
                    "last_date": last.session_date.isoformat(),
                    "n_closes": len(window),
                    "last_close": str(last.close),
                    "closes_sha256": digest,
                    "age_sessions": age,
                },
                "distribution": {
                    "family": "normal",
                    "of": f"{h}-session simple return",
                    "mean": _q(gross),
                    "sd": _q(sd),
                    "sd_raw_daily": _q(sd_raw),
                    "sd_floor_daily": str(SD_FLOOR),
                    "sd_floor_applied": sd_raw < SD_FLOOR,
                },
                "quantiles": {k: _q(v) for k, v in qs.items()},
                "expected_gross": _q(gross),
                "est_round_trip_cost": _q(cost),
                "expected_net": _q(gross - cost),
                "downside_q05": _q(qs["0.05"]),
                "quality": {
                    "n_returns": len(rets),
                    "flags": ["SD_FLOOR"] if sd_raw < SD_FLOOR else [],
                },
                "data_evidence": engine.evidence,
                "note": NOTE,
            }
            records.append(rec)
    return records, coverage


def _phi(x: Decimal) -> Decimal:
    return Decimal(str(round(0.5 * (1 + math.erf(float(x) / math.sqrt(2))), 6)))


def score(engine: PracticeEngine, rec: dict[str, Any]) -> dict[str, Any] | None:
    """Score a matured record, or None if its maturity session has not been reached."""
    mat = rec["maturity_session"]
    if mat is None:
        return None
    m = engine.market
    at = decision_time(m.session_dates[mat])
    out_day = m.session_dates[mat]
    bars = [b for b in m.history(rec["instrument_id"], at) if b.session_date == out_day]
    base = {"forecast_id": rec["forecast_id"], "scored_at": at.isoformat(), "maturity_session": mat}
    if not bars:
        return base | {"status": "NO_OUTCOME", "reason": f"no close for {out_day.isoformat()}"}
    y = bars[0].close / Decimal(rec["inputs"]["last_close"]) - 1
    mean, sd = Decimal(rec["distribution"]["mean"]), Decimal(rec["distribution"]["sd"])
    z = (y - mean) / sd
    qs = {Decimal(k): Decimal(v) for k, v in rec["quantiles"].items()}
    pinball = sum(
        ((y - q) * (tau - (1 if y < q else 0)) for tau, q in qs.items()), Decimal(0)
    ) / len(qs)
    qd = rec["quantiles"]
    return base | {
        "status": "SCORED",
        "realized_close": str(bars[0].close),
        "realized_date": out_day.isoformat(),
        "realized_return": _q(y),
        "z": _q(z),
        "pit": str(_phi(z)),
        "pinball_mean": _q(pinball),
        "in_80": Decimal(qd["0.10"]) <= y <= Decimal(qd["0.90"]),
        "in_90": Decimal(qd["0.05"]) <= y <= Decimal(qd["0.95"]),
    }


DDL = """
CREATE TABLE IF NOT EXISTS forecasts (
    forecast_id TEXT PRIMARY KEY, model_id TEXT NOT NULL, instrument_id TEXT NOT NULL,
    session INTEGER NOT NULL, horizon INTEGER NOT NULL, maturity_session INTEGER,
    payload TEXT NOT NULL, record_sha256 TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS fc_by_session ON forecasts (session, horizon);
CREATE INDEX IF NOT EXISTS fc_by_maturity ON forecasts (maturity_session);
CREATE TABLE IF NOT EXISTS scores (
    forecast_id TEXT PRIMARY KEY REFERENCES forecasts(forecast_id), maturity_session INTEGER NOT NULL,
    payload TEXT NOT NULL, score_sha256 TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS coverage (
    session INTEGER PRIMARY KEY, payload TEXT NOT NULL);
"""


class ForecastStore:
    """Append-only store. Ids are deterministic, so re-running a job cannot duplicate a record;
    a different payload under an existing id is an integrity error, not an overwrite."""

    def __init__(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(path, isolation_level=None, check_same_thread=False)
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.executescript(DDL)

    def close(self) -> None:
        self.conn.close()

    def _put(self, table: str, key: str, row: tuple[Any, ...], payload: str) -> bool:
        cur = self.conn.execute(
            f"SELECT payload FROM {table} WHERE forecast_id=?", (key,)
        ).fetchone()
        if cur is not None:
            if cur[0] != payload:
                raise ValueError(f"{table} {key}: a different payload already exists")
            return False
        marks = ",".join("?" * len(row))
        self.conn.execute(f"INSERT INTO {table} VALUES ({marks})", row)
        return True

    def add_forecast(self, rec: dict[str, Any]) -> bool:
        p = _canon(rec)
        return self._put(
            "forecasts",
            rec["forecast_id"],
            (
                rec["forecast_id"],
                rec["model_id"],
                rec["instrument_id"],
                rec["session"],
                rec["horizon_sessions"],
                rec["maturity_session"],
                p,
                _sha(p),
            ),
            p,
        )

    def add_score(self, sc: dict[str, Any]) -> bool:
        p = _canon(sc)
        return self._put(
            "scores", sc["forecast_id"], (sc["forecast_id"], sc["maturity_session"], p, _sha(p)), p
        )

    def set_coverage(self, session: int, rows: list[dict[str, Any]]) -> None:
        self.conn.execute("INSERT OR IGNORE INTO coverage VALUES (?,?)", (session, _canon(rows)))

    def coverage(self, session: int) -> list[dict[str, Any]] | None:
        r = self.conn.execute("SELECT payload FROM coverage WHERE session=?", (session,)).fetchone()
        return None if r is None else list(json.loads(r[0]))

    def forecasts(
        self,
        *,
        session: int | None = None,
        maturity: int | None = None,
        max_session: int | None = None,
    ) -> list[dict[str, Any]]:
        q, args = "SELECT payload FROM forecasts WHERE 1=1", []
        if session is not None:
            q += " AND session=?"
            args.append(session)
        if maturity is not None:
            q += " AND maturity_session=?"
            args.append(maturity)
        if max_session is not None:
            q += " AND session<=?"
            args.append(max_session)
        return [
            json.loads(r[0])
            for r in self.conn.execute(q + " ORDER BY session, instrument_id, horizon", args)
        ]

    def get(self, fid: str) -> dict[str, Any] | None:
        r = self.conn.execute(
            "SELECT payload FROM forecasts WHERE forecast_id=?", (fid,)
        ).fetchone()
        return None if r is None else dict(json.loads(r[0]))

    def scores(self, *, max_maturity: int | None = None) -> list[dict[str, Any]]:
        q, args = "SELECT payload FROM scores", []
        if max_maturity is not None:
            q += " WHERE maturity_session<=?"
            args.append(max_maturity)
        return [
            json.loads(r[0])
            for r in self.conn.execute(q + " ORDER BY maturity_session, forecast_id", args)
        ]

    def score_of(self, fid: str) -> dict[str, Any] | None:
        r = self.conn.execute("SELECT payload FROM scores WHERE forecast_id=?", (fid,)).fetchone()
        return None if r is None else dict(json.loads(r[0]))

    def check_hashes(self) -> list[str]:
        """Cheap integrity check: each stored payload still matches its recorded SHA-256."""
        bad = [
            k
            for k, p, h in self.conn.execute(
                "SELECT forecast_id, payload, record_sha256 FROM forecasts"
            )
            if _sha(p) != h
        ]
        bad += [
            k
            for k, p, h in self.conn.execute(
                "SELECT forecast_id, payload, score_sha256 FROM scores"
            )
            if _sha(p) != h
        ]
        return bad

    def counts(self) -> dict[str, int]:
        f = self.conn.execute("SELECT COUNT(*) FROM forecasts").fetchone()[0]
        s = self.conn.execute("SELECT COUNT(*) FROM scores").fetchone()[0]
        return {"forecasts": int(f), "scores": int(s)}


def record_session(engine: PracticeEngine, store: ForecastStore, session: int) -> dict[str, int]:
    """Job body: record forecasts at ``session`` and score everything maturing at ``session``."""
    recs, cov = compute(engine, session)
    added = sum(store.add_forecast(r) for r in recs)
    store.set_coverage(session, cov)
    scored = 0
    for r in store.forecasts(maturity=session):
        sc = score(engine, r)
        if sc is not None:
            scored += store.add_score(sc)
    return {"forecasts_added": added, "forecasts_at_session": len(recs), "scores_added": scored}


def verify(engine: PracticeEngine, store: ForecastStore) -> list[str]:
    """Recompute every stored record and score from the fixture; return the differences."""
    problems: list[str] = []
    for sess in sorted({r["session"] for r in store.forecasts()}):
        fresh = {r["forecast_id"]: r for r in compute(engine, sess)[0]}
        for r in store.forecasts(session=sess):
            if _canon(fresh.get(r["forecast_id"])) != _canon(r):
                problems.append(f"forecast {r['forecast_id']} does not recompute")
    for sc in store.scores():
        rec = store.get(sc["forecast_id"])
        if rec is None or _canon(score(engine, rec)) != _canon(sc):
            problems.append(f"score {sc['forecast_id']} does not recompute")
    return problems


def calibration(store: ForecastStore, horizon: int, max_maturity: int) -> dict[str, Any]:
    """Interval coverage and pinball loss over scores matured by ``max_maturity`` (no look-ahead)."""
    rows = []
    for sc in store.scores(max_maturity=max_maturity):
        rec = store.get(sc["forecast_id"])
        if rec and rec["horizon_sessions"] == horizon:
            rows.append(sc)
    scored = [r for r in rows if r["status"] == "SCORED"]
    n = len(scored)
    return {
        "horizon_sessions": horizon,
        "scored": n,
        "no_outcome": len(rows) - n,
        "in_80": sum(1 for r in scored if r["in_80"]),
        "in_90": sum(1 for r in scored if r["in_90"]),
        "mean_pinball": _q(sum((Decimal(r["pinball_mean"]) for r in scored), Decimal(0)) / n)
        if n
        else None,
        "nominal": {"in_80": "0.80", "in_90": "0.90"},
        "note": (
            "Scores come from one invented, deterministic price path, and forecasts with horizons "
            "longer than one session overlap. This checks the scoring machinery; it is not evidence "
            "of calibration."
        ),
    }
