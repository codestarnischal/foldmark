"""E3 forecast records on the SYNTHETIC fixture: known answers, point-in-time inputs, coverage,
scoring, append-only storage and recomputation. The model is illustrative; these tests check the
machinery, not forecast skill."""

from __future__ import annotations

import json
import sqlite3
import statistics
from decimal import Decimal

import pytest

from axiom.execution import forecast as fc
from axiom.execution import policy as pol
from axiom.execution.acceptance import build_engine
from axiom.execution.fixtures import decision_time

D = Decimal


@pytest.fixture
def eng(tmp_path):
    e = build_engine(tmp_path / "ledger.sqlite")
    yield e
    e.ledger.close()


@pytest.fixture
def store(tmp_path):
    s = fc.ForecastStore(tmp_path / "engine.sqlite")
    yield s
    s.close()


def rec(recs, iid, h):
    return next(r for r in recs if r["instrument_id"] == iid and r["horizon_sessions"] == h)


def test_known_answers_on_flat_and_trending_paths(eng):
    recs, _ = fc.compute(eng, 40)
    us = rec(recs, "syn:us-broad", 20)  # flat 16.00: zero mean, floor-width interval
    assert us["distribution"]["mean"] == "0.000000"
    assert us["distribution"]["sd"] == "0.022361"  # 0.005 * sqrt(20)
    assert us["distribution"]["sd_floor_applied"] is True and us["quality"]["flags"] == ["SD_FLOOR"]
    assert us["quantiles"]["0.10"] == "-0.028656" and us["quantiles"]["0.90"] == "0.028656"
    assert (
        us["est_round_trip_cost"] == "0.002000"
    )  # USD instrument: two 0.10% FX fees, ETF spread 0
    assert us["expected_net"] == "-0.002000"
    assert us["maturity_session"] == 60
    # alpha: 10.50 at s20 -> 12.50 at s40; mean = 0.1 * (12.5/10.5 - 1) * h/20
    a20, a1 = rec(recs, "syn:alpha", 20), rec(recs, "syn:alpha", 1)
    assert a20["expected_gross"] == "0.019048" and a1["expected_gross"] == "0.000952"
    assert a20["expected_net"] == "0.016248"  # minus 2 x (4 + 10) bps for an equity in CAD
    assert a20["inputs"]["first_date"] == eng.market.session_dates[20].isoformat()
    assert a20["inputs"]["last_close"] == "12.50"
    # h = 20 location equals the scan's fixture-momentum-v1 expected gross return
    assert D(a20["expected_gross"]) == (D("0.1") * (D("12.50") / D("10.50") - 1)).quantize(fc.Q)


def test_scale_without_the_floor_matches_an_independent_computation(eng):
    recs, _ = fc.compute(eng, 30)
    b = rec(recs, "syn:beta", 5)
    closes = [
        float(x.close)
        for x in eng.market.history("syn:beta", decision_time(eng.market.session_dates[30]))
    ][-21:]
    rets = [closes[i] / closes[i - 1] - 1 for i in range(1, 21)]
    sd = statistics.stdev(rets)
    assert sd > 0.005 and b["distribution"]["sd_floor_applied"] is False
    assert abs(float(b["distribution"]["sd"]) - sd * 5**0.5) < 2e-6
    mean = float(b["distribution"]["mean"])
    assert abs(float(b["quantiles"]["0.95"]) - (mean + 1.6448536 * sd * 5**0.5)) < 2e-6
    qs = [D(v) for _, v in sorted(b["quantiles"].items())]
    assert qs == sorted(qs)  # quantiles are monotone


def test_coverage_reports_every_requested_instrument(eng):
    _, cov = fc.compute(eng, 40)
    status = {c["instrument_id"]: c["status"] for c in cov}
    assert status == {
        "syn:us-broad": "FORECAST",
        "syn:ca-broad": "FORECAST",
        "syn:alpha": "FORECAST",
        "syn:beta": "STALE",
        "syn:gamma": "FORECAST",
        "syn:delta": "UNAVAILABLE",
        "syn:thin": "FORECAST",
        "syn:omega": "UNKNOWN",
    }
    recs, cov10 = fc.compute(eng, 10)
    assert recs == [] and {c["status"] for c in cov10} == {
        "INSUFFICIENT_HISTORY",
        "UNAVAILABLE",
        "UNKNOWN",
    }


def test_records_use_only_point_in_time_data(eng):
    """Removing every bar after session s leaves the records made at s unchanged."""
    s = 33
    before, _ = fc.compute(eng, s)
    cut = decision_time(eng.market.session_dates[s])
    eng.market.bars = {
        k: [b for b in v if b.available_at <= cut] for k, v in eng.market.bars.items()
    }
    after, _ = fc.compute(eng, s)
    assert json.dumps(before, sort_keys=True) == json.dumps(after, sort_keys=True)
    assert all(r["inputs"]["last_date"] <= eng.market.session_dates[s].isoformat() for r in before)


def test_ids_are_deterministic_and_the_model_drives_no_orders(eng):
    a, _ = fc.compute(eng, 40)
    b, _ = fc.compute(eng, 40)
    assert [r["forecast_id"] for r in a] == [r["forecast_id"] for r in b]
    assert len({r["forecast_id"] for r in a}) == len(a)
    assert all(fc.MODEL_ID not in models for models in pol.MODEL_ALLOWLIST.values())


def test_scoring_known_outcomes(eng):
    recs, _ = fc.compute(eng, 40)
    flat = fc.score(eng, rec(recs, "syn:us-broad", 1))
    assert flat["status"] == "SCORED" and flat["realized_return"] == "0.000000"
    assert flat["z"] == "0.000000" and flat["pit"] == "0.5" and flat["in_80"] and flat["in_90"]
    q = {D(k): D(v) for k, v in rec(recs, "syn:us-broad", 1)["quantiles"].items()}
    pin = sum(((0 - v) * (t - (1 if 0 < v else 0)) for t, v in q.items()), D(0)) / 7
    assert flat["pinball_mean"] == str(pin.quantize(fc.Q))
    a = fc.score(eng, rec(recs, "syn:alpha", 20))  # 12.50 -> 12.70 at s60
    assert a["realized_close"] == "12.70" and a["realized_return"] == "0.016000"
    assert a["scored_at"] == decision_time(eng.market.session_dates[60]).isoformat()
    assert a["in_80"] is True and D(a["z"]) < 0
    assert fc.score(eng, rec(recs, "syn:alpha", 5)) is not None
    late, _ = fc.compute(eng, 62)
    assert rec(late, "syn:alpha", 5)["maturity_session"] is None
    assert fc.score(eng, rec(late, "syn:alpha", 5)) is None  # outcome beyond the fixture: unscored


def test_missing_outcome_is_recorded_not_dropped(eng):
    recs, _ = fc.compute(eng, 30)
    b = rec(recs, "syn:beta", 20)  # beta has no bars after s37; maturity s50
    sc = fc.score(eng, b)
    assert sc["status"] == "NO_OUTCOME" and "no close" in sc["reason"]


def test_store_is_append_only_and_jobs_are_idempotent(eng, store):
    first = fc.record_session(eng, store, 40)
    again = fc.record_session(eng, store, 40)
    assert first["forecasts_added"] == 15 and again["forecasts_added"] == 0
    assert store.counts()["forecasts"] == 15
    r = store.forecasts(session=40)[0]
    with pytest.raises(ValueError, match="different payload"):
        store.add_forecast(r | {"expected_net": "9.999999"})


def test_verify_and_hash_checks_catch_tampering(eng, store, tmp_path):
    for s in range(20, 45):
        fc.record_session(eng, store, s)
    assert fc.verify(eng, store) == [] and store.check_hashes() == []
    raw = sqlite3.connect(tmp_path / "engine.sqlite")
    fid, payload = raw.execute(
        "SELECT forecast_id, payload FROM forecasts WHERE session=30 LIMIT 1"
    ).fetchone()
    p = json.loads(payload)
    p["quantiles"]["0.90"] = "0.500000"
    raw.execute("UPDATE forecasts SET payload=? WHERE forecast_id=?", (fc._canon(p), fid))
    raw.commit()
    assert store.check_hashes() == [fid]  # payload no longer matches its hash
    raw.execute(
        "UPDATE forecasts SET record_sha256=? WHERE forecast_id=?", (fc._sha(fc._canon(p)), fid)
    )
    raw.commit()
    raw.close()
    assert store.check_hashes() == []  # a consistent rewrite passes the cheap check...
    assert f"forecast {fid} does not recompute" in fc.verify(eng, store)  # ...but not recomputation


def test_calibration_never_counts_outcomes_after_the_cutoff(eng, store):
    for s in range(65):
        fc.record_session(eng, store, s)
    c30 = fc.calibration(store, 1, 30)
    c64 = fc.calibration(store, 1, 64)
    assert c30["scored"] < c64["scored"]
    n30 = sum(
        1
        for sc in store.scores(max_maturity=30)
        if store.get(sc["forecast_id"])["horizon_sessions"] == 1
    )
    assert c30["scored"] + c30["no_outcome"] == n30
    assert all(sc["maturity_session"] <= 30 for sc in store.scores(max_maturity=30))
