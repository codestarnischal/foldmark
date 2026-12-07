"""Point-in-time questions over the event store.

Every function takes ``as_of`` and sees only what was available (or, for audit, ingested) by then.
Execution uses RAW prices; research returns use the total-return series built here from RAW bars
plus split and dividend events known at ``as_of``. Missing or stale inputs raise or are reported;
nothing is filled in silently.
"""

from __future__ import annotations

import itertools
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal

from axiom.dataplane.events import (
    REAL_ORIGINS,
    Bar,
    BrokerCash,
    BrokerPosition,
    CorporateAction,
    Event,
    EventKind,
    FeedMode,
    FxRate,
    InstrumentDef,
    Origin,
    PriceBasis,
    Quality,
    Quote,
    SessionDef,
    SymbolChange,
    UniverseMembership,
    utc,
)
from axiom.dataplane.store import Basis, EventStore


class DataUnavailable(LookupError):
    """No visible fact answers the question at this time."""


class StaleData(LookupError):
    """The newest visible fact is older than the freshness limit."""


# --- latest values and joins -------------------------------------------------------------------


def latest(
    store: EventStore, kind: EventKind, entity_id: str, as_of: datetime, basis: Basis = "available"
) -> Event | None:
    evs = store.visible(kind, as_of, basis, entity_id)
    return evs[-1] if evs else None


def asof_join(
    store: EventStore,
    kind: EventKind,
    entity_id: str,
    times: Sequence[datetime],
    basis: Basis = "available",
) -> list[tuple[datetime, Event | None, float | None]]:
    """For each time: the newest fact visible then, and its age in seconds (None if none)."""
    out = []
    for t in times:
        ev = latest(store, kind, entity_id, t, basis)
        age = None if ev is None else (utc(t) - ev.observed_at).total_seconds()
        out.append((t, ev, age))
    return out


# --- identities, symbols and universes ---------------------------------------------------------


def instruments(store: EventStore, as_of: datetime) -> dict[str, InstrumentDef]:
    out: dict[str, InstrumentDef] = {}
    for ev in store.visible(EventKind.INSTRUMENT, as_of):
        assert isinstance(ev.payload, InstrumentDef)
        out[ev.payload.instrument_id] = ev.payload
    return out


def symbol_on(store: EventStore, instrument_id: str, day: date, as_of: datetime) -> str | None:
    defs = instruments(store, as_of)
    if instrument_id not in defs:
        return None
    sym = defs[instrument_id].symbol
    changes = [
        e.payload for e in store.visible(EventKind.SYMBOL_CHANGE, as_of, entity_id=instrument_id)
    ]
    for ch in sorted(changes, key=lambda c: c.effective):  # type: ignore[attr-defined]
        assert isinstance(ch, SymbolChange)
        if ch.effective <= day:
            sym = ch.new_symbol
    return sym


def listed_on(defn: InstrumentDef, day: date) -> bool:
    if defn.listed_from and day < defn.listed_from:
        return False
    return not (defn.delisted_on and day > defn.delisted_on)


def resolve_symbol(store: EventStore, symbol: str, mic: str, day: date, as_of: datetime) -> str:
    """Stable instrument id for a ticker on a venue on a date (tickers move; ids do not)."""
    hits = [
        iid
        for iid, d in instruments(store, as_of).items()
        if d.mic == mic and listed_on(d, day) and symbol_on(store, iid, day, as_of) == symbol
    ]
    if len(hits) != 1:
        raise DataUnavailable(f"{symbol}@{mic} on {day}: {len(hits)} instruments match")
    return hits[0]


def universe(store: EventStore, universe_id: str, day: date, as_of: datetime) -> list[str]:
    defs = instruments(store, as_of)
    members = set()
    for ev in store.visible(EventKind.UNIVERSE_MEMBERSHIP, as_of):
        m = ev.payload
        assert isinstance(m, UniverseMembership)
        if m.universe_id != universe_id or day < m.start or (m.end and day >= m.end):
            continue
        d = defs.get(m.instrument_id)
        if d is not None and listed_on(d, day):
            members.add(m.instrument_id)
    return sorted(members)


# --- corporate actions and return bases ---------------------------------------------------------


def actions(store: EventStore, instrument_id: str, as_of: datetime) -> list[CorporateAction]:
    acts = [
        e.payload for e in store.visible(EventKind.CORPORATE_ACTION, as_of, entity_id=instrument_id)
    ]
    return sorted((a for a in acts if isinstance(a, CorporateAction)), key=lambda a: a.ex_date)


def raw_bars(store: EventStore, instrument_id: str, as_of: datetime) -> list[Bar]:
    bars = [e.payload for e in store.visible(EventKind.BAR, as_of, entity_id=instrument_id)]
    out = [b for b in bars if isinstance(b, Bar) and b.basis is PriceBasis.RAW]
    return sorted(out, key=lambda b: b.session_date)


@dataclass(frozen=True)
class ReturnRow:
    session_date: date
    raw_close: Decimal
    split_factor: Decimal  # shares after / before on this ex-date (1 if none)
    dividend: Decimal  # cash per share going ex on this date (0 if none)
    total_return: Decimal | None  # simple return for this session; None on the first row


def total_returns(store: EventStore, instrument_id: str, as_of: datetime) -> list[ReturnRow]:
    """Research basis: r_t = f_t × (C_t + D_t) / C_{t−1} − 1 from RAW closes, where f_t is the
    split factor and D_t the dividend per (new) share going ex on session t. Only actions known at
    ``as_of`` apply, so a split announced later cannot leak into an earlier backtest."""
    bars = raw_bars(store, instrument_id, as_of)
    acts = actions(store, instrument_id, as_of)
    rows: list[ReturnRow] = []
    prev: Bar | None = None
    for b in bars:
        f = Decimal(1)
        div = Decimal(0)
        for a in acts:
            if a.ex_date == b.session_date:
                if a.action == "SPLIT":
                    f *= a.split_factor
                elif a.action == "CASH_DIVIDEND" and a.amount is not None:
                    div += a.amount
        r = None if prev is None else f * (b.close + div) / prev.close - 1
        rows.append(ReturnRow(b.session_date, b.close, f, div, r))
        prev = b
    return rows


@dataclass(frozen=True)
class BasisIssue:
    instrument_id: str
    session_date: date
    close_ratio: Decimal
    reason: str


_COMMON_SPLITS = (Decimal(2), Decimal(3), Decimal("1.5"), Decimal(4), Decimal(5), Decimal(10))


def basis_check(
    store: EventStore, instrument_id: str, as_of: datetime, tolerance: Decimal = Decimal("0.03")
) -> list[BasisIssue]:
    """Flag RAW close-to-close jumps that look like an unrecorded split (or reverse split), and
    recorded splits whose ex-date shows no jump (the provider's 'raw' series was pre-adjusted)."""
    issues: list[BasisIssue] = []
    rows = total_returns(store, instrument_id, as_of)
    for prev, cur in itertools.pairwise(rows):
        ratio = cur.raw_close / prev.raw_close
        if cur.split_factor != 1:
            expected = 1 / cur.split_factor
            if abs(ratio - expected) > abs(ratio - 1):
                issues.append(
                    BasisIssue(
                        instrument_id,
                        cur.session_date,
                        ratio,
                        "recorded split but no price jump: series may be adjusted",
                    )
                )
            continue
        for k in _COMMON_SPLITS:
            for target in (1 / k, k):
                if abs(ratio - target) <= tolerance * target:
                    issues.append(
                        BasisIssue(
                            instrument_id,
                            cur.session_date,
                            ratio,
                            f"jump near 1:{k} or {k}:1 with no recorded split",
                        )
                    )
    return issues


# --- freshness, sessions and coverage ----------------------------------------------------------

FRESHNESS = {  # how old the newest price may be while its venue is open
    FeedMode.REALTIME: timedelta(seconds=15),
    FeedMode.DELAYED: timedelta(minutes=20),
    FeedMode.SNAPSHOT: timedelta(minutes=20),
    FeedMode.END_OF_DAY: timedelta(days=4),  # previous completed session, across weekends
    FeedMode.REPLAY: timedelta(days=4),
    FeedMode.SYNTHETIC: timedelta(days=4),
}


def session_state(store: EventStore, mic: str, at: datetime) -> str:
    """OPEN, CLOSED or UNKNOWN (no calendar event covers the date)."""
    t = utc(at)
    for ev in store.visible(EventKind.SESSION, at):
        s = ev.payload
        assert isinstance(s, SessionDef)
        if s.mic != mic or s.session_date != t.date():
            continue
        if s.status == "CLOSED" or s.opens_at is None or s.closes_at is None:
            return "CLOSED"
        return "OPEN" if s.opens_at <= t < s.closes_at else "CLOSED"
    return "UNKNOWN"


BAR_PUBLICATION_GRACE = timedelta(hours=1)  # a session's daily bar is expected by close + 1 h


def expected_bar_session(store: EventStore, mic: str, as_of: datetime) -> date | None:
    """The latest session whose daily bar should be published by ``as_of`` (None if the venue's
    calendar is unknown)."""
    t = utc(as_of)
    best: date | None = None
    for ev in store.visible(EventKind.SESSION, as_of):
        s = ev.payload
        assert isinstance(s, SessionDef)
        if s.mic != mic or s.closes_at is None or s.status == "CLOSED":
            continue
        if s.closes_at + BAR_PUBLICATION_GRACE <= t and (best is None or s.session_date > best):
            best = s.session_date
    return best


@dataclass(frozen=True)
class CoverageRow:
    instrument_id: str
    status: str  # FRESH | STALE | MISSING | NOT_LISTED | UNKNOWN_INSTRUMENT
    session: str
    feed_mode: str | None
    origin: str | None
    observed_at: str | None
    age_seconds: float | None
    publication_lag_seconds: float | None  # available_at − observed_at
    ingest_lag_seconds: float | None  # ingested_at − available_at
    flags: tuple[str, ...]


def _newest_price(store: EventStore, iid: str, as_of: datetime) -> Event | None:
    cands = [
        e
        for e in (
            latest(store, EventKind.QUOTE, iid, as_of),
            latest(store, EventKind.BAR, iid, as_of),
        )
        if e is not None
    ]
    return max(cands, key=lambda e: e.observed_at) if cands else None


def coverage(store: EventStore, requested: Iterable[str], as_of: datetime) -> list[CoverageRow]:
    defs = instruments(store, as_of)
    out = []
    for iid in requested:
        d = defs.get(iid)
        if d is None:
            out.append(
                CoverageRow(
                    iid, "UNKNOWN_INSTRUMENT", "UNKNOWN", None, None, None, None, None, None, ()
                )
            )
            continue
        sess = session_state(store, d.mic, as_of)
        if not listed_on(d, utc(as_of).date()):
            out.append(CoverageRow(iid, "NOT_LISTED", sess, None, None, None, None, None, None, ()))
            continue
        ev = _newest_price(store, iid, as_of)
        if ev is None:
            out.append(CoverageRow(iid, "MISSING", sess, None, None, None, None, None, None, ()))
            continue
        age = utc(as_of) - ev.observed_at
        flags = set(q.value for q in ev.quality)
        if isinstance(ev.payload, Quote) and (ev.payload.bid is None or ev.payload.ask is None):
            flags.add(Quality.MISSING_SIDE.value)
        expected = expected_bar_session(store, d.mic, as_of)
        if isinstance(ev.payload, Bar) and expected is not None:
            # Daily data: fresh only if the latest due session's bar is present.
            fresh = ev.payload.session_date >= expected
        elif ev.kind is EventKind.QUOTE and sess != "OPEN":
            # Closed venue: the last quote is as fresh as it gets, but must postdate the last close.
            fresh = expected is None or ev.observed_at.date() >= expected
        else:
            fresh = age <= FRESHNESS[ev.feed_mode]
        status = "FRESH" if fresh else "STALE"
        out.append(
            CoverageRow(
                iid,
                status,
                sess,
                ev.feed_mode.value,
                ev.origin.value,
                ev.observed_at.isoformat(),
                age.total_seconds(),
                (ev.available_at - ev.observed_at).total_seconds(),
                (ev.ingested_at - ev.available_at).total_seconds(),
                tuple(sorted(flags)),
            )
        )
    return out


def coverage_summary(rows: Sequence[CoverageRow]) -> dict[str, int]:
    out: dict[str, int] = {"requested": len(rows)}
    for r in rows:
        out[r.status.lower()] = out.get(r.status.lower(), 0) + 1
    out["real"] = sum(1 for r in rows if r.origin in {o.value for o in REAL_ORIGINS})
    return out


def executable_price(
    store: EventStore, instrument_id: str, side: str, as_of: datetime, *, require_real: bool
) -> tuple[Decimal, Event]:
    """Price an order may be checked against: ask for a buy, bid for a sell, from a FRESH quote.
    With ``require_real`` a synthetic or simulated quote is refused (fail closed)."""
    rows = coverage(store, [instrument_id], as_of)
    if rows[0].status != "FRESH":
        raise StaleData(f"{instrument_id}: {rows[0].status} (session {rows[0].session})")
    ev = latest(store, EventKind.QUOTE, instrument_id, as_of)
    if ev is None or not isinstance(ev.payload, Quote):
        raise DataUnavailable(f"{instrument_id}: no quote")
    if require_real and not ev.is_real:
        raise DataUnavailable(f"{instrument_id}: quote origin {ev.origin} is not an observation")
    px = ev.payload.ask if side == "BUY" else ev.payload.bid
    if px is None:
        raise DataUnavailable(f"{instrument_id}: quote has no {'ask' if side == 'BUY' else 'bid'}")
    return px, ev


# --- FX --------------------------------------------------------------------------------------


def fx_rate(
    store: EventStore, base: str, quote: str, as_of: datetime, max_age: timedelta
) -> tuple[Decimal, Event]:
    """Units of `quote` per 1 `base`, from the newest visible fixing in either direction."""
    best: tuple[Decimal, Event] | None = None
    for ev in store.visible(EventKind.FX_RATE, as_of):
        p = ev.payload
        assert isinstance(p, FxRate)
        if (p.base, p.quote) == (base, quote):
            cand = (p.rate, ev)
        elif (p.base, p.quote) == (quote, base):
            cand = (Decimal(1) / p.rate, ev)
        else:
            continue
        if best is None or ev.observed_at > best[1].observed_at:
            best = cand
    if best is None:
        raise DataUnavailable(f"no {base}/{quote} rate visible at {as_of.isoformat()}")
    if utc(as_of) - best[1].observed_at > max_age:
        raise StaleData(
            f"{base}/{quote} fixing {best[1].observed_at.isoformat()} older than {max_age}"
        )
    return best


# --- reconciliation ----------------------------------------------------------------------------


@dataclass(frozen=True)
class Break:
    account_id: str
    item: str  # instrument id or "cash:CCY"
    internal: Decimal
    broker: Decimal
    kind: str  # POSITION | CASH_SETTLED | CASH_UNSETTLED | UNKNOWN_AT_BROKER | UNKNOWN_INTERNALLY


def reconcile(
    store: EventStore,
    account_id: str,
    as_of: datetime,
    positions: dict[str, Decimal],
    cash: dict[str, tuple[Decimal, Decimal]],
    quantity_tolerance: Decimal = Decimal("0.000001"),
) -> list[Break]:
    """Compare the internal book (positions; cash as (settled, unsettled) per currency) with the
    newest broker snapshot visible at ``as_of``. Returns every difference; empty means reconciled.
    Only BROKER-origin events count as the broker's view."""
    bpos: dict[str, Decimal] = {}
    bcash: dict[str, tuple[Decimal, Decimal]] = {}
    for ev in store.visible(EventKind.BROKER_POSITION, as_of, entity_id=account_id):
        if ev.origin is Origin.BROKER and isinstance(ev.payload, BrokerPosition):
            bpos[ev.payload.instrument_id] = ev.payload.quantity
    for ev in store.visible(EventKind.BROKER_CASH, as_of, entity_id=account_id):
        if ev.origin is Origin.BROKER and isinstance(ev.payload, BrokerCash):
            bcash[ev.payload.currency] = (ev.payload.settled, ev.payload.unsettled)
    breaks: list[Break] = []
    for iid in sorted(set(bpos) | set(positions)):
        mine, theirs = positions.get(iid, Decimal(0)), bpos.get(iid, Decimal(0))
        if abs(mine - theirs) > quantity_tolerance:
            kind = (
                "UNKNOWN_AT_BROKER"
                if iid not in bpos
                else "UNKNOWN_INTERNALLY"
                if iid not in positions
                else "POSITION"
            )
            breaks.append(Break(account_id, iid, mine, theirs, kind))
    for ccy in sorted(set(bcash) | set(cash)):
        ms, mu = cash.get(ccy, (Decimal(0), Decimal(0)))
        bs, bu = bcash.get(ccy, (Decimal(0), Decimal(0)))
        if ms != bs:
            breaks.append(Break(account_id, f"cash:{ccy}", ms, bs, "CASH_SETTLED"))
        if mu != bu:
            breaks.append(Break(account_id, f"cash:{ccy}", mu, bu, "CASH_UNSETTLED"))
    return breaks


# --- refresh planning ----------------------------------------------------------------------------


def refresh_plan(
    universe_ids: Sequence[str],
    holdings: Iterable[str],
    shortlist: Iterable[str],
    last_refreshed: dict[str, datetime],
    now: datetime,
    budget: int,
) -> list[str]:
    """Order instruments for the next refresh within a provider request budget: holdings first,
    then shortlisted candidates, then the rest of the covered universe oldest-first. Instruments
    outside the universe are never requested."""
    covered = set(universe_ids)
    epoch = datetime(1970, 1, 1, tzinfo=now.tzinfo)

    def age_key(i: str) -> tuple[datetime, str]:
        return (last_refreshed.get(i, epoch), i)

    held = sorted((i for i in set(holdings) if i in covered), key=age_key)
    short = sorted((i for i in set(shortlist) - set(held) if i in covered), key=age_key)
    rest = sorted(covered - set(held) - set(short), key=age_key)
    return (held + short + rest)[: max(budget, 0)]
