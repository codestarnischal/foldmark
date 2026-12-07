"""Canonical data plane: point-in-time correctness, append-only versions, corporate actions,
symbol changes, delistings, stale quotes, FX, reconciliation and the Bank of Canada adapter.

All market values below are invented test numbers (SYNTHETIC) except the recorded Bank of Canada
snapshot test, which reads the real file under data/raw when it exists."""

from __future__ import annotations

import json
import random
import sqlite3
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

import pytest

from axiom.dataplane import views as v
from axiom.dataplane.events import (
    Bar,
    BrokerCash,
    BrokerPosition,
    CorporateAction,
    Event,
    EventError,
    EventKind,
    FeedMode,
    FxRate,
    InstrumentDef,
    Origin,
    Quality,
    Quote,
    SessionDef,
    SymbolChange,
    UniverseMembership,
)
from axiom.dataplane.providers import boc_fx
from axiom.dataplane.providers import fixture as fixture_provider
from axiom.dataplane.store import EventStore, RevisionConflict
from axiom.execution.acceptance import FIXTURE_DIR
from axiom.paths import raw_dir

D = Decimal
T0 = datetime(2026, 3, 2, 14, 30, tzinfo=UTC)  # a Monday open on XNYS (synthetic calendar)


def mk(
    key,
    payload,
    observed,
    available=None,
    ingested=None,
    *,
    version=1,
    entity=None,
    origin=Origin.SYNTHETIC,
    mode=None,
    seq=None,
    source="test",
    venue="XNYS",
    ccy="USD",
):
    mode = mode or (FeedMode.SYNTHETIC if origin is Origin.SYNTHETIC else FeedMode.REALTIME)
    available = available or observed
    return Event(
        key,
        version,
        entity or getattr(payload, "instrument_id", "x"),
        venue,
        ccy,
        observed,
        available,
        ingested or available,
        source,
        "t1",
        origin,
        mode,
        payload,
        sequence=seq,
    )


def bar(iid, day, close, observed=None, **kw):
    c = D(close)
    obs = observed or datetime.combine(day, datetime.min.time(), tzinfo=UTC) + timedelta(hours=21)
    return mk(f"bar:{iid}:{day}", Bar(iid, day, "1d", c, c, c, c, 1000), obs, **kw)


def inst(iid, symbol="AAA", mic="XNYS", **kw):
    p = InstrumentDef(iid, symbol, mic, "EQUITY", "USD", iid, D("0.01"), **kw)
    return mk(f"instrument:{iid}", p, T0 - timedelta(days=30))


@pytest.fixture
def store(tmp_path):
    s = EventStore(tmp_path / "dp.sqlite")
    yield s
    s.close()


# --- contract ------------------------------------------------------------------------------


def test_event_contract_rejects_naive_times_floats_lookahead_and_mislabelled_origin():
    with pytest.raises(EventError):
        mk("q", Quote("i", D(1), D(2)), datetime(2026, 1, 1))  # naive
    with pytest.raises(EventError):
        Quote("i", 1.0, 2.0)  # floats
    with pytest.raises(EventError):
        Quote("i", D(3), D(2))  # crossed
    with pytest.raises(EventError, match="cannot be known"):
        mk("q", Quote("i", D(1), D(2)), T0, available=T0 - timedelta(seconds=1))
    with pytest.raises(EventError):
        mk("q", Quote("i", D(1), D(2)), T0, origin=Origin.SYNTHETIC, mode=FeedMode.REALTIME)
    with pytest.raises(EventError):
        mk("q", Quote("i", D(1), D(2)), T0, origin=Origin.OBSERVED, mode=FeedMode.SYNTHETIC)
    e = mk("q", Quote("i", D(1), D(2)), T0)
    assert Quality.SYNTHETIC in e.quality and not e.is_real
    assert Event.from_row(e.to_row()) == e


def test_store_is_append_only_idempotent_and_refuses_conflicting_versions(store, tmp_path):
    e = bar("i1", date(2026, 3, 2), "10")
    assert store.append(e).inserted and not store.append(e).inserted
    with pytest.raises(RevisionConflict):
        store.append(bar("i1", date(2026, 3, 2), "11"))
    with pytest.raises(sqlite3.DatabaseError, match="append-only"):
        store.conn.execute("UPDATE events SET payload='{}'")
    with pytest.raises(sqlite3.DatabaseError, match="append-only"):
        store.conn.execute("DELETE FROM events")
    assert store.count() == 1


def test_out_of_order_arrival_gives_identical_point_in_time_answers(tmp_path):
    days = [date(2026, 3, 2) + timedelta(days=i) for i in range(10)]
    evs = [bar("i1", d, str(10 + i)) for i, d in enumerate(days)]
    shuffled = evs[:]
    random.Random(7).shuffle(shuffled)
    a, b = EventStore(tmp_path / "a.sqlite"), EventStore(tmp_path / "b.sqlite")
    a.extend(evs)
    flagged = [r for r in b.extend(shuffled) if Quality.OUT_OF_ORDER in r.flags]
    assert flagged  # late arrivals are marked, not dropped
    for d in days:
        t = datetime.combine(d, datetime.min.time(), tzinfo=UTC) + timedelta(hours=22)
        la = v.latest(a, EventKind.BAR, "i1", t)
        lb = v.latest(b, EventKind.BAR, "i1", t)
        assert la is not None and lb is not None and la.payload == lb.payload


def test_revisions_become_visible_only_once_published(store):
    d = date(2026, 3, 2)
    first = bar("i1", d, "10")
    store.append(first)
    fix_time = first.available_at + timedelta(days=1)
    corrected = replace(
        bar("i1", d, "10.5"), version=2, available_at=fix_time, ingested_at=fix_time
    )
    res = store.append(corrected)
    assert Quality.REVISION in res.flags
    before = v.latest(store, EventKind.BAR, "i1", fix_time - timedelta(seconds=1))
    after = v.latest(store, EventKind.BAR, "i1", fix_time)
    assert before.payload.close == D("10") and after.payload.close == D("10.5")
    assert [e.version for e in store.versions(first.natural_key)] == [1, 2]


def test_available_basis_versus_ingested_basis(store):
    late = bar("i1", date(2026, 3, 2), "10")
    late = replace(late, ingested_at=late.available_at + timedelta(days=2))
    store.append(late)
    t = late.available_at + timedelta(hours=1)
    assert v.latest(store, EventKind.BAR, "i1", t, basis="available") is not None
    assert v.latest(store, EventKind.BAR, "i1", t, basis="ingested") is None  # we did not know yet
    assert v.latest(store, EventKind.BAR, "i1", late.ingested_at, basis="ingested") is not None


def test_sequence_gaps_are_flagged(store):
    q = Quote("i1", D(1), D(2))
    assert not store.append(mk("q1", q, T0, seq=1)).flags & {Quality.SEQUENCE_GAP}
    assert not store.append(mk("q2", q, T0 + timedelta(seconds=1), seq=2)).flags & {
        Quality.SEQUENCE_GAP
    }
    assert Quality.SEQUENCE_GAP in store.append(mk("q5", q, T0 + timedelta(seconds=2), seq=5)).flags


# --- corporate actions -------------------------------------------------------------------------


def test_total_return_across_split_and_dividend(store):
    d0, d1, d2 = date(2026, 3, 2), date(2026, 3, 3), date(2026, 3, 4)
    store.extend([bar("i1", d0, "100"), bar("i1", d1, "50.5"), bar("i1", d2, "50")])
    announce = T0 - timedelta(days=10)
    store.append(
        mk("ca:split", CorporateAction("i1", "SPLIT", d1, ratio_new=2, ratio_old=1), announce)
    )
    store.append(
        mk(
            "ca:div",
            CorporateAction("i1", "CASH_DIVIDEND", d2, amount=D("0.5"), currency="USD"),
            announce,
        )
    )
    rows = v.total_returns(store, "i1", T0 + timedelta(days=5))
    assert rows[0].total_return is None
    assert rows[1].total_return == D("0.01")  # 2 × 50.5 / 100 − 1
    assert rows[2].total_return == D("0")  # (50 + 0.5) / 50.5 − 1
    assert v.basis_check(store, "i1", T0 + timedelta(days=5)) == []


def test_split_known_later_is_not_applied_early_and_basis_problems_are_flagged(store):
    d0, d1 = date(2026, 3, 2), date(2026, 3, 3)
    store.extend([bar("i1", d0, "100"), bar("i1", d1, "50")])
    known_at = T0 + timedelta(days=3)
    store.append(
        mk("ca:split", CorporateAction("i1", "SPLIT", d1, ratio_new=2, ratio_old=1), known_at)
    )
    early = T0 + timedelta(days=2)
    assert v.total_returns(store, "i1", early)[1].total_return == D("-0.5")  # what was knowable
    assert v.basis_check(store, "i1", early)[0].reason.startswith("jump near 1:2")
    assert v.total_returns(store, "i1", known_at)[1].total_return == D("0")
    # A provider 'raw' series that was already split-adjusted shows no jump on the ex-date.
    store.extend([bar("i2", d0, "50"), bar("i2", d1, "50.2")])
    store.append(mk("ca:split2", CorporateAction("i2", "SPLIT", d1, ratio_new=2, ratio_old=1), T0))
    issues = v.basis_check(store, "i2", known_at)
    assert issues and "adjusted" in issues[0].reason


# --- identity, universe, delisting ---------------------------------------------------------------


def test_symbol_change_and_delisting(store):
    store.append(inst("id:1", "OLD"))
    store.append(inst("id:2", "GONE", delisted_on=date(2026, 3, 3)))
    store.append(mk("sym:1", SymbolChange("id:1", "OLD", "NEW", "XNYS", date(2026, 3, 4)), T0))
    for iid in ("id:1", "id:2"):
        store.append(mk(f"u:{iid}", UniverseMembership("u", iid, date(2026, 1, 1)), T0))
    asof = T0 + timedelta(days=10)
    assert v.resolve_symbol(store, "OLD", "XNYS", date(2026, 3, 3), asof) == "id:1"
    assert v.resolve_symbol(store, "NEW", "XNYS", date(2026, 3, 4), asof) == "id:1"
    with pytest.raises(v.DataUnavailable):
        v.resolve_symbol(store, "OLD", "XNYS", date(2026, 3, 5), asof)
    assert v.universe(store, "u", date(2026, 3, 3), asof) == ["id:1", "id:2"]
    assert v.universe(store, "u", date(2026, 3, 4), asof) == ["id:1"]
    rows = v.coverage(store, ["id:2", "id:9"], datetime(2026, 3, 5, 15, tzinfo=UTC))
    assert [r.status for r in rows] == ["NOT_LISTED", "UNKNOWN_INSTRUMENT"]


# --- freshness and executable prices -----------------------------------------------------------


def _session(store, day):
    store.append(
        mk(
            f"sess:{day}",
            SessionDef(
                "XNYS",
                day,
                datetime.combine(day, datetime.min.time(), tzinfo=UTC)
                + timedelta(hours=14, minutes=30),
                datetime.combine(day, datetime.min.time(), tzinfo=UTC) + timedelta(hours=21),
                "REGULAR",
            ),
            T0 - timedelta(days=30),
        )
    )


def test_stale_quote_blocks_execution_and_synthetic_quotes_are_not_observations(store):
    store.append(inst("id:1"))
    _session(store, T0.date())
    q_at = T0 + timedelta(minutes=10)
    store.append(
        mk(
            "q:1",
            Quote("id:1", D("10.00"), D("10.02")),
            q_at,
            origin=Origin.OBSERVED,
            mode=FeedMode.REALTIME,
        )
    )
    px, ev = v.executable_price(
        store, "id:1", "BUY", q_at + timedelta(seconds=5), require_real=True
    )
    assert px == D("10.02") and ev.origin is Origin.OBSERVED
    with pytest.raises(v.StaleData, match="STALE"):
        v.executable_price(store, "id:1", "BUY", q_at + timedelta(seconds=30), require_real=True)
    row = v.coverage(store, ["id:1"], q_at + timedelta(seconds=30))[0]
    assert (row.status, row.session, row.feed_mode, row.age_seconds) == (
        "STALE",
        "OPEN",
        "REALTIME",
        30.0,
    )
    store.append(mk("q:2", Quote("id:1", D("10.00"), D("10.02")), q_at + timedelta(minutes=1)))
    with pytest.raises(v.DataUnavailable, match="not an observation"):
        v.executable_price(
            store, "id:1", "BUY", q_at + timedelta(minutes=1, seconds=1), require_real=True
        )
    store.append(
        mk(
            "q:3",
            Quote("id:1", None, D("10.02")),
            q_at + timedelta(minutes=2),
            origin=Origin.OBSERVED,
            mode=FeedMode.REALTIME,
        )
    )
    t = q_at + timedelta(minutes=2, seconds=1)
    assert "MISSING_SIDE" in v.coverage(store, ["id:1"], t)[0].flags
    with pytest.raises(v.DataUnavailable, match="no bid"):
        v.executable_price(store, "id:1", "SELL", t, require_real=True)


def test_fx_conversion_inverse_and_staleness(store):
    store.append(
        mk("fx:1", FxRate("USD", "CAD", D("1.25"), "test"), T0, entity="USD/CAD", ccy="CAD")
    )
    rate, _ = v.fx_rate(store, "CAD", "USD", T0 + timedelta(hours=1), timedelta(days=4))
    assert rate == D("0.8")
    with pytest.raises(v.StaleData):
        v.fx_rate(store, "USD", "CAD", T0 + timedelta(days=5), timedelta(days=4))
    with pytest.raises(v.DataUnavailable):
        v.fx_rate(store, "USD", "EUR", T0 + timedelta(hours=1), timedelta(days=4))


def test_reconciliation_reports_every_break_and_ignores_simulated_broker_events(store):
    t = T0 + timedelta(hours=1)
    store.append(
        mk(
            "bp:1",
            BrokerPosition("acct", "id:1", D("10")),
            T0,
            origin=Origin.BROKER,
            mode=FeedMode.SNAPSHOT,
            entity="acct",
        )
    )
    store.append(
        mk(
            "bp:2",
            BrokerPosition("acct", "id:2", D("5")),
            T0,
            origin=Origin.BROKER,
            mode=FeedMode.SNAPSHOT,
            entity="acct",
        )
    )
    store.append(
        mk(
            "bc:1",
            BrokerCash("acct", "CAD", D("100.00"), D("20.00")),
            T0,
            origin=Origin.BROKER,
            mode=FeedMode.SNAPSHOT,
            entity="acct",
            ccy="CAD",
        )
    )
    store.append(
        mk("bp:sim", BrokerPosition("acct", "id:3", D("7")), T0, entity="acct")
    )  # SYNTHETIC
    assert (
        v.reconcile(
            store, "acct", t, {"id:1": D("10"), "id:2": D("5")}, {"CAD": (D("100.00"), D("20.00"))}
        )
        == []
    )
    breaks = v.reconcile(
        store, "acct", t, {"id:1": D("9"), "id:4": D("1")}, {"CAD": (D("100.00"), D("0"))}
    )
    assert {(b.item, b.kind) for b in breaks} == {
        ("id:1", "POSITION"),
        ("id:2", "UNKNOWN_INTERNALLY"),
        ("id:4", "UNKNOWN_AT_BROKER"),
        ("cash:CAD", "CASH_UNSETTLED"),
    }


def test_refresh_plan_prioritises_holdings_then_shortlist_within_budget():
    now = T0
    last = {
        "a": now - timedelta(hours=1),
        "b": now - timedelta(hours=5),
        "c": now - timedelta(hours=9),
    }
    plan = v.refresh_plan(
        ["a", "b", "c", "d", "e"],
        holdings=["c", "zz"],
        shortlist=["e"],
        last_refreshed=last,
        now=now,
        budget=4,
    )
    assert plan == ["c", "e", "d", "b"]  # 'zz' is outside the universe; 'd' never refreshed


# --- providers ----------------------------------------------------------------------------------

VALET_SAMPLE = {  # invented values in the Valet response shape (not Bank of Canada data)
    "terms": {"url": "https://www.bankofcanada.ca/terms/"},
    "seriesDetail": {"FXUSDCAD": {"metadata": {"unit": "Canadian dollars per US dollar"}}},
    "observations": [
        {"d": "2026-03-02", "FXUSDCAD": {"v": "1.1000"}},
        {"d": "2026-03-03", "FXUSDCAD": {"v": ""}},
        {"d": "2026-03-04", "FXUSDCAD": {"v": "1.2000"}},
    ],
}


def test_valet_adapter_timing_flags_revisions_and_origin(store):
    ingested = datetime(2026, 3, 5, tzinfo=UTC)
    batch = boc_fx.parse(json.dumps(VALET_SAMPLE), ingested, Origin.OBSERVED, "valet-v1")
    assert [e.payload.rate for e in batch.events] == [D("1.1000"), D("1.2000")]
    assert batch.skipped_missing == ["2026-03-03"]
    e = batch.events[0]
    assert e.observed_at == datetime(2026, 3, 2, 21, 30, tzinfo=UTC)  # 16:30 EST
    assert {Quality.INDICATIVE, Quality.ASSUMED_AVAILABILITY} <= e.quality
    assert boc_fx.ingest(store, batch).stored == 2
    assert boc_fx.ingest(store, batch).unchanged == 2
    changed = json.loads(json.dumps(VALET_SAMPLE))
    changed["observations"][2]["FXUSDCAD"]["v"] = "1.2100"
    rep = boc_fx.ingest(
        store, boc_fx.parse(json.dumps(changed), ingested, Origin.OBSERVED, "valet-v1")
    )
    assert rep.revised == 1
    before_close = datetime(2026, 3, 4, 21, 29, tzinfo=UTC)
    assert v.fx_rate(store, "USD", "CAD", before_close, timedelta(days=4))[0] == D("1.1000")
    assert v.fx_rate(
        store, "USD", "CAD", datetime(2026, 3, 4, 21, 30, tzinfo=UTC), timedelta(days=4)
    )[0] == D("1.2100")
    with pytest.raises(EventError):
        boc_fx.parse(json.dumps(VALET_SAMPLE), ingested, Origin.SYNTHETIC, "x")


def test_fixture_provider_is_synthetic_and_point_in_time(store):
    evs = fixture_provider.events(FIXTURE_DIR)
    assert all(e.origin is Origin.SYNTHETIC for e in evs)
    store.extend(evs)
    first_bar = v.latest(
        store, EventKind.BAR, "syn:us-broad", datetime(2026, 1, 5, 21, 14, tzinfo=UTC)
    )
    assert first_bar is None  # published at 21:15
    rows = v.coverage(
        store, ["syn:us-broad", "syn:delta", "syn:omega"], datetime(2026, 1, 6, 15, tzinfo=UTC)
    )
    assert [r.status for r in rows] == ["FRESH", "MISSING", "UNKNOWN_INSTRUMENT"]
    assert rows[0].origin == "SYNTHETIC" and v.coverage_summary(rows)["real"] == 0


@pytest.mark.realdata
def test_recorded_bank_of_canada_snapshot_replays_point_in_time(store):
    try:
        text, retrieved, snap = boc_fx.load_recorded(raw_dir())
    except FileNotFoundError:
        pytest.skip("no recorded Bank of Canada snapshot under data/raw")
    batch = boc_fx.parse(text, retrieved, Origin.RECORDED, f"valet:{snap[:12]}")
    rep = boc_fx.ingest(store, batch)
    assert rep.stored == len(batch.events) > 2000 and rep.first == "2017-01-03"
    last = batch.events[-1]
    assert last.origin is Origin.RECORDED and last.feed_mode is FeedMode.REPLAY
    day = last.observed_at.date()
    rate_after, ev = v.fx_rate(store, "USD", "CAD", last.observed_at, timedelta(days=4))
    assert ev.natural_key.endswith(day.isoformat()) and rate_after == last.payload.rate
    _rate_before, ev_before = v.fx_rate(
        store, "USD", "CAD", last.observed_at - timedelta(seconds=1), timedelta(days=5)
    )
    assert (
        ev_before.observed_at < last.observed_at
    )  # the day's fixing is not visible before 16:30 ET


def test_canonical_coverage_matches_the_engine_scan_at_session_40(store):
    """Two implementations, one answer: the data plane's coverage and the E1 scan agree."""
    store.extend(fixture_provider.events(FIXTURE_DIR))
    as_of = datetime(2026, 3, 3, 22, 30, tzinfo=UTC)  # session 40, after its bars are published
    ids = [*v.universe(store, fixture_provider.UNIVERSE, as_of.date(), as_of), "syn:omega"]
    by_status = {r.instrument_id: r.status for r in v.coverage(store, ids, as_of)}
    assert by_status == {
        "syn:alpha": "FRESH",
        "syn:beta": "STALE",
        "syn:ca-broad": "FRESH",
        "syn:delta": "MISSING",
        "syn:gamma": "FRESH",
        "syn:thin": "FRESH",
        "syn:us-broad": "FRESH",
        "syn:omega": "UNKNOWN_INSTRUMENT",
    }
    early = datetime(2026, 3, 3, 21, 30, tzinfo=UTC)  # before session 40's bars are due
    assert {r.status for r in v.coverage(store, ["syn:alpha"], early)} == {"FRESH"}
