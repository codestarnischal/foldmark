"""Canonical typed events.

Every material record is an ``Event``: an envelope with stable identity, venue, currency, three
timestamps, source and version, sequence, origin and quality flags, around one typed payload.

Timestamps (all UTC, timezone-aware):

* ``observed_at``: when the fact happened according to its source (bar end, quote time, fixing
  time, broker report time).
* ``available_at``: the earliest time a participant could have known it (publication). Point-in-
  time research reads only events with ``available_at <= as_of``.
* ``ingested_at``: when this system stored it. Audit replay of "what did we know" reads only
  events with ``ingested_at <= as_of``.

``natural_key`` names the fact (e.g. one daily bar of one instrument). Corrections arrive as new
events with the same natural key and a higher ``version``; nothing is updated in place.

``origin`` keeps provenance honest: a SIMULATED paper fill or a SYNTHETIC fixture value can never
be presented as an OBSERVED market or broker fact.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field, fields
from datetime import UTC, date, datetime
from decimal import Decimal
from enum import StrEnum
from typing import Any, ClassVar


class Origin(StrEnum):
    OBSERVED = "OBSERVED"  # fetched from a provider during this run
    RECORDED = "RECORDED"  # replayed from a stored provider snapshot (with manifest)
    BROKER = "BROKER"  # authoritative report from a broker or aggregator
    SYNTHETIC = "SYNTHETIC"  # deterministic fixture; never real market data
    SIMULATED = "SIMULATED"  # paper simulator output (fills, statuses)
    DERIVED = "DERIVED"  # computed by AXIOM from other events


REAL_ORIGINS = frozenset({Origin.OBSERVED, Origin.RECORDED, Origin.BROKER})


class FeedMode(StrEnum):
    REALTIME = "REALTIME"
    DELAYED = "DELAYED"
    END_OF_DAY = "END_OF_DAY"
    SNAPSHOT = "SNAPSHOT"  # point-in-time pull (e.g. account positions)
    REPLAY = "REPLAY"  # recorded input played back
    SYNTHETIC = "SYNTHETIC"


class Quality(StrEnum):
    OK = "OK"
    ASSUMED_AVAILABILITY = "ASSUMED_AVAILABILITY"  # publication time assumed, not observed
    INDICATIVE = "INDICATIVE"  # not an executable price (e.g. a central-bank fixing)
    REVISION = "REVISION"  # supersedes an earlier version of the same fact
    OUT_OF_ORDER = "OUT_OF_ORDER"  # arrived after a later fact for the same entity
    SEQUENCE_GAP = "SEQUENCE_GAP"  # provider sequence skipped numbers before this event
    STALE_AT_INGEST = "STALE_AT_INGEST"  # already older than its freshness limit when stored
    BASIS_SUSPECT = "BASIS_SUSPECT"  # price jump looks like an unrecorded split or adjustment
    MISSING_SIDE = "MISSING_SIDE"  # quote without bid or ask
    SYNTHETIC = "SYNTHETIC"


class PriceBasis(StrEnum):
    RAW = "RAW"  # as traded; the only basis used to simulate or route orders
    SPLIT_ADJUSTED = "SPLIT_ADJUSTED"
    TOTAL_RETURN = "TOTAL_RETURN"  # split and distribution adjusted; research only


class EventKind(StrEnum):
    INSTRUMENT = "INSTRUMENT"
    SYMBOL_CHANGE = "SYMBOL_CHANGE"
    UNIVERSE_MEMBERSHIP = "UNIVERSE_MEMBERSHIP"
    SESSION = "SESSION"
    QUOTE = "QUOTE"
    TRADE = "TRADE"
    BAR = "BAR"
    CORPORATE_ACTION = "CORPORATE_ACTION"
    FX_RATE = "FX_RATE"
    FUNDAMENTAL = "FUNDAMENTAL"
    BROKER_POSITION = "BROKER_POSITION"
    BROKER_CASH = "BROKER_CASH"
    BROKER_ORDER = "BROKER_ORDER"
    BROKER_FILL = "BROKER_FILL"


class EventError(ValueError):
    """An event violates the canonical contract (rejected before storage)."""


def utc(ts: datetime) -> datetime:
    if ts.tzinfo is None:
        raise EventError(f"naive datetime {ts!r}: every timestamp must be timezone-aware")
    return ts.astimezone(UTC)


def _dec(v: Any, name: str, *, positive: bool = False, allow_none: bool = False) -> Any:
    if v is None:
        if allow_none:
            return None
        raise EventError(f"{name} is required")
    if isinstance(v, float):
        raise EventError(f"{name}: floats are not accepted for prices or amounts; use Decimal")
    d = Decimal(str(v)) if not isinstance(v, Decimal) else v
    if not d.is_finite():
        raise EventError(f"{name} must be finite")
    if positive and d <= 0:
        raise EventError(f"{name} must be positive, got {d}")
    return d


# --- payloads ----------------------------------------------------------------------------------


@dataclass(frozen=True)
class Payload:
    kind: ClassVar[EventKind]

    def to_json(self) -> dict[str, Any]:
        out: dict[str, Any] = {}
        for f in fields(self):
            v = getattr(self, f.name)
            if isinstance(v, Decimal):
                v = str(v)
            elif isinstance(v, datetime):
                v = utc(v).isoformat()
            elif isinstance(v, date):
                v = v.isoformat()
            elif isinstance(v, StrEnum):
                v = v.value
            out[f.name] = v
        return out


@dataclass(frozen=True)
class InstrumentDef(Payload):
    kind: ClassVar[EventKind] = EventKind.INSTRUMENT
    instrument_id: str
    symbol: str
    mic: str
    asset_class: str  # EQUITY | ETF
    currency: str
    name: str
    tick_size: Decimal
    lot_size: int = 1
    fractional: bool = False
    listed_from: date | None = None
    delisted_on: date | None = None  # last trading day, when known

    def __post_init__(self) -> None:
        if self.asset_class not in ("EQUITY", "ETF"):
            raise EventError(f"unsupported asset class {self.asset_class}")
        object.__setattr__(self, "tick_size", _dec(self.tick_size, "tick_size", positive=True))


@dataclass(frozen=True)
class SymbolChange(Payload):
    kind: ClassVar[EventKind] = EventKind.SYMBOL_CHANGE
    instrument_id: str
    old_symbol: str
    new_symbol: str
    mic: str
    effective: date


@dataclass(frozen=True)
class UniverseMembership(Payload):
    kind: ClassVar[EventKind] = EventKind.UNIVERSE_MEMBERSHIP
    universe_id: str
    instrument_id: str
    start: date
    end: date | None = None  # exclusive; None = still a member


@dataclass(frozen=True)
class SessionDef(Payload):
    kind: ClassVar[EventKind] = EventKind.SESSION
    mic: str
    session_date: date
    opens_at: datetime | None
    closes_at: datetime | None
    status: str  # REGULAR | EARLY_CLOSE | CLOSED


@dataclass(frozen=True)
class Quote(Payload):
    kind: ClassVar[EventKind] = EventKind.QUOTE
    instrument_id: str
    bid: Decimal | None
    ask: Decimal | None
    bid_size: int | None = None
    ask_size: int | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "bid", _dec(self.bid, "bid", positive=True, allow_none=True))
        object.__setattr__(self, "ask", _dec(self.ask, "ask", positive=True, allow_none=True))
        if self.bid is not None and self.ask is not None and self.bid > self.ask:
            raise EventError(f"crossed quote: bid {self.bid} > ask {self.ask}")

    @property
    def mid(self) -> Decimal | None:
        if self.bid is None or self.ask is None:
            return None
        return (self.bid + self.ask) / 2

    @property
    def spread_bps(self) -> Decimal | None:
        m = self.mid
        if m is None or self.bid is None or self.ask is None:
            return None
        return (self.ask - self.bid) / m * Decimal(10000)


@dataclass(frozen=True)
class Trade(Payload):
    kind: ClassVar[EventKind] = EventKind.TRADE
    instrument_id: str
    price: Decimal
    size: int

    def __post_init__(self) -> None:
        object.__setattr__(self, "price", _dec(self.price, "price", positive=True))


@dataclass(frozen=True)
class Bar(Payload):
    kind: ClassVar[EventKind] = EventKind.BAR
    instrument_id: str
    session_date: date
    interval: str  # "1d" (intraday intervals need contracts that permit them)
    open: Decimal
    high: Decimal
    low: Decimal
    close: Decimal
    volume: int
    basis: PriceBasis = PriceBasis.RAW

    def __post_init__(self) -> None:
        for name in ("open", "high", "low", "close"):
            object.__setattr__(self, name, _dec(getattr(self, name), name, positive=True))
        if not (self.low <= min(self.open, self.close) and self.high >= max(self.open, self.close)):
            raise EventError(f"inconsistent bar for {self.instrument_id} {self.session_date}")
        if self.volume < 0:
            raise EventError("volume must be >= 0")


@dataclass(frozen=True)
class CorporateAction(Payload):
    kind: ClassVar[EventKind] = EventKind.CORPORATE_ACTION
    instrument_id: str
    action: str  # SPLIT | CASH_DIVIDEND | DELISTING
    ex_date: date
    ratio_new: int | None = None  # SPLIT: new shares per ratio_old old shares
    ratio_old: int | None = None
    amount: Decimal | None = None  # CASH_DIVIDEND per share
    currency: str | None = None
    pay_date: date | None = None

    def __post_init__(self) -> None:
        if self.action == "SPLIT":
            if (
                not (self.ratio_new and self.ratio_old)
                or self.ratio_new <= 0
                or self.ratio_old <= 0
            ):
                raise EventError("a split needs positive ratio_new and ratio_old")
        elif self.action == "CASH_DIVIDEND":
            object.__setattr__(self, "amount", _dec(self.amount, "amount", positive=True))
            if not self.currency:
                raise EventError("a dividend needs a currency")
        elif self.action != "DELISTING":
            raise EventError(f"unsupported corporate action {self.action}")

    @property
    def split_factor(self) -> Decimal:
        """Shares after / shares before (2-for-1 → 2)."""
        return Decimal(self.ratio_new or 1) / Decimal(self.ratio_old or 1)


@dataclass(frozen=True)
class FxRate(Payload):
    kind: ClassVar[EventKind] = EventKind.FX_RATE
    base: str  # 1 unit of base ...
    quote: str  # ... costs `rate` units of quote
    rate: Decimal
    fixing: str  # e.g. "BoC daily average"
    executable: bool = False

    def __post_init__(self) -> None:
        object.__setattr__(self, "rate", _dec(self.rate, "rate", positive=True))
        if self.base == self.quote:
            raise EventError("FX base and quote must differ")


@dataclass(frozen=True)
class Fundamental(Payload):
    kind: ClassVar[EventKind] = EventKind.FUNDAMENTAL
    instrument_id: str
    event_type: str  # EARNINGS_SCHEDULED | EARNINGS_RELEASED
    event_date: date
    detail: str = ""


@dataclass(frozen=True)
class BrokerPosition(Payload):
    kind: ClassVar[EventKind] = EventKind.BROKER_POSITION
    account_id: str
    instrument_id: str
    quantity: Decimal

    def __post_init__(self) -> None:
        object.__setattr__(self, "quantity", _dec(self.quantity, "quantity"))


@dataclass(frozen=True)
class BrokerCash(Payload):
    kind: ClassVar[EventKind] = EventKind.BROKER_CASH
    account_id: str
    currency: str
    settled: Decimal
    unsettled: Decimal = Decimal(0)

    def __post_init__(self) -> None:
        object.__setattr__(self, "settled", _dec(self.settled, "settled"))
        object.__setattr__(self, "unsettled", _dec(self.unsettled, "unsettled"))


@dataclass(frozen=True)
class BrokerOrder(Payload):
    kind: ClassVar[EventKind] = EventKind.BROKER_ORDER
    account_id: str
    client_order_id: str
    broker_order_id: str | None
    instrument_id: str
    side: str
    quantity: Decimal
    status: str
    filled_quantity: Decimal = Decimal(0)

    def __post_init__(self) -> None:
        object.__setattr__(self, "quantity", _dec(self.quantity, "quantity", positive=True))
        object.__setattr__(self, "filled_quantity", _dec(self.filled_quantity, "filled_quantity"))


@dataclass(frozen=True)
class BrokerFill(Payload):
    kind: ClassVar[EventKind] = EventKind.BROKER_FILL
    account_id: str
    client_order_id: str
    fill_id: str
    instrument_id: str
    side: str
    quantity: Decimal
    price: Decimal
    fee: Decimal
    fee_currency: str

    def __post_init__(self) -> None:
        object.__setattr__(self, "quantity", _dec(self.quantity, "quantity", positive=True))
        object.__setattr__(self, "price", _dec(self.price, "price", positive=True))
        object.__setattr__(self, "fee", _dec(self.fee, "fee"))


PAYLOAD_TYPES: dict[EventKind, type[Payload]] = {
    cls.kind: cls
    for cls in (
        InstrumentDef,
        SymbolChange,
        UniverseMembership,
        SessionDef,
        Quote,
        Trade,
        Bar,
        CorporateAction,
        FxRate,
        Fundamental,
        BrokerPosition,
        BrokerCash,
        BrokerOrder,
        BrokerFill,
    )
}


def _payload_from_json(kind: EventKind, data: dict[str, Any]) -> Payload:
    cls = PAYLOAD_TYPES[kind]
    kwargs: dict[str, Any] = {}
    hints = {f.name: f.type for f in fields(cls)}
    for name, value in data.items():
        t = str(hints.get(name, ""))
        if value is None:
            kwargs[name] = None
        elif "Decimal" in t:
            kwargs[name] = Decimal(value)
        elif "datetime" in t:
            kwargs[name] = datetime.fromisoformat(value)
        elif "date" in t:
            kwargs[name] = date.fromisoformat(value)
        elif "PriceBasis" in t:
            kwargs[name] = PriceBasis(value)
        else:
            kwargs[name] = value
    return cls(**kwargs)


# --- envelope ----------------------------------------------------------------------------------


@dataclass(frozen=True)
class Event:
    natural_key: str
    version: int
    entity_id: str
    venue: str
    currency: str | None
    observed_at: datetime
    available_at: datetime
    ingested_at: datetime
    source: str
    source_version: str
    origin: Origin
    feed_mode: FeedMode
    payload: Payload
    sequence: int | None = None
    quality: frozenset[Quality] = field(default_factory=frozenset)

    def __post_init__(self) -> None:
        for name in ("observed_at", "available_at", "ingested_at"):
            object.__setattr__(self, name, utc(getattr(self, name)))
        if self.version < 1:
            raise EventError("version starts at 1")
        if self.available_at < self.observed_at and self.payload.kind not in (
            EventKind.INSTRUMENT,
            EventKind.SESSION,
            EventKind.UNIVERSE_MEMBERSHIP,
            EventKind.CORPORATE_ACTION,
            EventKind.FUNDAMENTAL,
            EventKind.SYMBOL_CHANGE,
        ):
            raise EventError(
                f"{self.natural_key}: available_at precedes observed_at (a fact cannot be known "
                "before it happens)"
            )
        if self.origin in (Origin.SYNTHETIC,) and Quality.SYNTHETIC not in self.quality:
            object.__setattr__(self, "quality", frozenset(self.quality | {Quality.SYNTHETIC}))
        if self.origin is Origin.SYNTHETIC and self.feed_mode is not FeedMode.SYNTHETIC:
            raise EventError("synthetic events must use feed mode SYNTHETIC")
        if self.feed_mode is FeedMode.SYNTHETIC and self.origin is not Origin.SYNTHETIC:
            raise EventError("feed mode SYNTHETIC is reserved for synthetic events")

    @property
    def kind(self) -> EventKind:
        return self.payload.kind

    @property
    def is_real(self) -> bool:
        return self.origin in REAL_ORIGINS

    def payload_json(self) -> str:
        return json.dumps(self.payload.to_json(), sort_keys=True, separators=(",", ":"))

    @property
    def event_id(self) -> str:
        body = f"{self.source}|{self.natural_key}|{self.version}|{self.payload_json()}"
        return "ev-" + hashlib.sha256(body.encode()).hexdigest()[:24]

    def to_row(self) -> dict[str, Any]:
        return {
            "event_id": self.event_id,
            "kind": self.kind.value,
            "natural_key": self.natural_key,
            "version": self.version,
            "entity_id": self.entity_id,
            "venue": self.venue,
            "currency": self.currency,
            "observed_at": self.observed_at.isoformat(),
            "available_at": self.available_at.isoformat(),
            "ingested_at": self.ingested_at.isoformat(),
            "source": self.source,
            "source_version": self.source_version,
            "sequence": self.sequence,
            "origin": self.origin.value,
            "feed_mode": self.feed_mode.value,
            "quality": ",".join(sorted(q.value for q in self.quality)),
            "payload": self.payload_json(),
        }

    @classmethod
    def from_row(cls, row: dict[str, Any]) -> Event:
        kind = EventKind(row["kind"])
        return cls(
            natural_key=row["natural_key"],
            version=int(row["version"]),
            entity_id=row["entity_id"],
            venue=row["venue"],
            currency=row["currency"],
            observed_at=datetime.fromisoformat(row["observed_at"]),
            available_at=datetime.fromisoformat(row["available_at"]),
            ingested_at=datetime.fromisoformat(row["ingested_at"]),
            source=row["source"],
            source_version=row["source_version"],
            origin=Origin(row["origin"]),
            feed_mode=FeedMode(row["feed_mode"]),
            payload=_payload_from_json(kind, json.loads(row["payload"])),
            sequence=row["sequence"],
            quality=frozenset(Quality(q) for q in row["quality"].split(",") if q),
        )

    def describe(self) -> dict[str, Any]:
        d = {k: v for k, v in self.to_row().items() if k != "payload"}
        d["payload"] = self.payload.to_json()
        return d
