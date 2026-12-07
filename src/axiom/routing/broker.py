"""Typed broker adapter contract, a contract double with fault injection, and the capability matrix.

There is no adapter in this codebase that can send an order to a real broker. The contract double
implements the documented behaviour a real adapter must provide (client-order-id de-duplication,
lookup by client order id, cancel that can lose a race with a fill, execution reports with unique
ids) and lets tests inject the failures a real network produces. A read-only adapter has no code
path that submits: its scope is fixed by the class, not by configuration.
"""

from __future__ import annotations

import threading
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from decimal import Decimal
from enum import StrEnum
from typing import Protocol

from axiom.routing.contracts import (
    BrokerCapabilities,
    OrderSheet,
    OrderStatus,
    OrderType,
    TimeInForce,
)


class BrokerError(RuntimeError):
    pass


class BrokerTimeout(BrokerError):
    """No response: the request may or may not have reached the broker."""


class BrokerUnavailable(BrokerError):
    """The adapter can prove the request never left (connection refused before any byte)."""


class BrokerRejected(BrokerError):
    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


class ScopeError(BrokerError):
    """The connection's provider-granted scope does not include this operation."""


@dataclass(frozen=True)
class SubmitRequest:
    client_order_id: str
    account: str
    instrument_id: str
    side: str
    quantity: Decimal
    order_type: OrderType
    limit_price: Decimal | None
    time_in_force: TimeInForce

    @classmethod
    def from_sheet(cls, s: OrderSheet) -> SubmitRequest:
        return cls(
            client_order_id=s.client_order_id,
            account=s.account,
            instrument_id=s.instrument_id,
            side=s.side,
            quantity=s.quantity,
            order_type=s.order_type,
            limit_price=s.limit_price,
            time_in_force=s.time_in_force,
        )


@dataclass(frozen=True)
class BrokerAck:
    client_order_id: str
    broker_order_id: str
    accepted_at: datetime


@dataclass(frozen=True)
class BrokerEvent:
    """An execution report or status change, as delivered by webhook or polling."""

    event_id: str  # unique per delivery source; duplicates are re-deliveries
    client_order_id: str
    kind: str  # ACK | FILL | CANCELED | CANCEL_REJECTED | REJECTED | EXPIRED
    at: datetime
    exec_id: str | None = None  # unique per execution, across webhook and poll
    quantity: Decimal | None = None
    price: Decimal | None = None
    reason: str | None = None


@dataclass(frozen=True)
class BrokerOrderState:
    client_order_id: str
    broker_order_id: str
    status: OrderStatus
    quantity: Decimal
    filled_quantity: Decimal
    fills: tuple[BrokerEvent, ...]


class BrokerAdapter(Protocol):
    capabilities: BrokerCapabilities

    def submit(self, req: SubmitRequest) -> BrokerAck: ...

    def lookup(self, client_order_id: str) -> BrokerOrderState | None: ...

    def cancel(self, client_order_id: str, at: datetime) -> BrokerEvent: ...


# -- capability matrix ------------------------------------------------------------------------

PAPER_CAPABILITIES = BrokerCapabilities(
    broker="foldmark-paper",
    connection_scope="TRADE",
    order_types=frozenset({OrderType.MARKET, OrderType.LIMIT}),
    time_in_force=frozenset({TimeInForce.DAY, TimeInForce.GTC, TimeInForce.IOC}),
    fractional=False,
    asset_classes=frozenset({"EQUITY", "ETF"}),
    currencies=frozenset({"CAD", "USD"}),
    client_order_ids=True,
    order_lookup=True,
    cancel=True,
    partial_fills_reported=True,
    max_orders_per_minute=60,
    production_approved=False,
    simulated=True,
    verified_from="axiom.routing.broker.ContractBroker (this repository)",
)

# Provider rows record what was confirmed from public documentation during this build (see
# docs/REFERENCES_VERIFIED.md). None is integrated: each needs partner credentials and, for
# trading, the provider's production approval and Foldmark's regulatory decision.
CAPABILITY_MATRIX: dict[str, BrokerCapabilities] = {
    "foldmark-paper": PAPER_CAPABILITIES,
    "snaptrade:questrade": BrokerCapabilities(
        broker="snaptrade:questrade",
        connection_scope="READ",
        simulated=False,
        verified_from="SnapTrade docs: Questrade via OAuth; trading access level not confirmed",
    ),
    "snaptrade:interactive-brokers": BrokerCapabilities(
        broker="snaptrade:interactive-brokers",
        connection_scope="READ",
        simulated=False,
        verified_from="SnapTrade docs: IBKR connection is read-only",
    ),
    "snaptrade:wealthsimple": BrokerCapabilities(
        broker="snaptrade:wealthsimple",
        connection_scope="READ",
        simulated=False,
        verified_from=(
            "SnapTrade docs: credentials entered in SnapTrade's portal (never in Foldmark);"
            " trading not confirmed"
        ),
    ),
}


class ReadOnlyBrokerAdapter:
    """Base for a view-only connection. Submitting or cancelling is not implemented, whatever the
    configuration says: there is no code path to a trade endpoint."""

    def __init__(self, capabilities: BrokerCapabilities) -> None:
        if capabilities.connection_scope != "READ":
            raise ValueError("ReadOnlyBrokerAdapter only carries READ capabilities")
        self.capabilities = capabilities

    def submit(self, req: SubmitRequest) -> BrokerAck:
        raise ScopeError(f"{self.capabilities.broker} is a read-only connection")

    def cancel(self, client_order_id: str, at: datetime) -> BrokerEvent:
        raise ScopeError(f"{self.capabilities.broker} is a read-only connection")

    def lookup(self, client_order_id: str) -> BrokerOrderState | None:
        return None


# -- the contract double ----------------------------------------------------------------------


class Fault(StrEnum):
    TIMEOUT_BEFORE_ACCEPT = "TIMEOUT_BEFORE_ACCEPT"  # request lost: no order exists
    TIMEOUT_AFTER_ACCEPT = "TIMEOUT_AFTER_ACCEPT"  # response lost: the order exists
    UNAVAILABLE = "UNAVAILABLE"  # connection refused: nothing sent
    REJECT = "REJECT"
    LOOKUP_STALE = "LOOKUP_STALE"  # lookup misses an order that exists (eventual consistency)
    LOOKUP_TIMEOUT = "LOOKUP_TIMEOUT"
    CANCEL_TIMEOUT = "CANCEL_TIMEOUT"


@dataclass
class _Order:
    req: SubmitRequest
    broker_order_id: str
    status: OrderStatus
    filled: Decimal = Decimal(0)
    fills: list[BrokerEvent] = field(default_factory=list)


class ContractBroker:
    """In-memory broker implementing the adapter contract, with deterministic fault injection."""

    def __init__(self, capabilities: BrokerCapabilities = PAPER_CAPABILITIES) -> None:
        self.capabilities = capabilities
        self.orders: dict[str, _Order] = {}
        self.calls: list[tuple[str, str]] = []  # (operation, client order id), in call order
        self.events: list[BrokerEvent] = []  # every report the broker emitted, in order
        self._faults: dict[str, list[Fault]] = {"submit": [], "lookup": [], "cancel": []}
        self._seq = 0
        self.on_submit: Callable[[SubmitRequest], None] | None = None  # test hook (e.g. block)
        self._lock = threading.Lock()
        self.now = datetime(2026, 1, 1, tzinfo=UTC)  # the broker's own clock; tests advance it

    def inject(self, operation: str, *faults: Fault) -> None:
        self._faults[operation].extend(faults)

    def _fault(self, operation: str) -> Fault | None:
        q = self._faults[operation]
        return q.pop(0) if q else None

    def _next(self, prefix: str) -> str:
        self._seq += 1
        return f"{prefix}-{self._seq:05d}"

    def _emit(self, ev: BrokerEvent) -> BrokerEvent:
        self.events.append(ev)
        return ev

    @property
    def accepted(self) -> int:
        return len(self.orders)

    def submit(self, req: SubmitRequest) -> BrokerAck:
        self.calls.append(("submit", req.client_order_id))
        if self.on_submit is not None:
            self.on_submit(req)
        fault = self._fault("submit")
        if fault is Fault.UNAVAILABLE:
            raise BrokerUnavailable("connection refused")
        if fault is Fault.TIMEOUT_BEFORE_ACCEPT:
            raise BrokerTimeout("no response (request lost)")
        if fault is Fault.REJECT:
            raise BrokerRejected("insufficient buying power at broker")
        with self._lock:
            existing = self.orders.get(req.client_order_id)
            if existing is None:
                existing = _Order(req, self._next("B"), OrderStatus.OPEN)
                self.orders[req.client_order_id] = existing
                self._emit(BrokerEvent(self._next("evt"), req.client_order_id, "ACK", self.now))
            # A resend with the same client order id returns the existing order (de-duplication).
        if fault is Fault.TIMEOUT_AFTER_ACCEPT:
            raise BrokerTimeout("no response (order accepted, response lost)")
        return BrokerAck(req.client_order_id, existing.broker_order_id, self.now)

    def lookup(self, client_order_id: str) -> BrokerOrderState | None:
        self.calls.append(("lookup", client_order_id))
        fault = self._fault("lookup")
        if fault is Fault.LOOKUP_TIMEOUT:
            raise BrokerTimeout("lookup timed out")
        o = self.orders.get(client_order_id)
        if o is None or fault is Fault.LOOKUP_STALE:
            return None
        return BrokerOrderState(
            client_order_id,
            o.broker_order_id,
            o.status,
            o.req.quantity,
            o.filled,
            tuple(o.fills),
        )

    def cancel(self, client_order_id: str, at: datetime) -> BrokerEvent:
        self.calls.append(("cancel", client_order_id))
        if self._fault("cancel") is Fault.CANCEL_TIMEOUT:
            raise BrokerTimeout("cancel timed out")
        o = self.orders.get(client_order_id)
        if o is None:
            return self._emit(
                BrokerEvent(
                    self._next("evt"),
                    client_order_id,
                    "CANCEL_REJECTED",
                    at,
                    reason="unknown order",
                )
            )
        if o.status in (OrderStatus.FILLED, OrderStatus.CANCELED, OrderStatus.EXPIRED):
            return self._emit(
                BrokerEvent(
                    self._next("evt"),
                    client_order_id,
                    "CANCEL_REJECTED",
                    at,
                    reason=f"order {o.status}",
                )
            )
        o.status = OrderStatus.CANCELED
        return self._emit(BrokerEvent(self._next("evt"), client_order_id, "CANCELED", at))

    # -- exchange-side drivers used by tests and drills ------------------------------------------

    def execute(
        self,
        client_order_id: str,
        quantity: Decimal,
        price: Decimal,
        at: datetime,
        *,
        force: bool = False,
    ) -> BrokerEvent:
        """An execution at the venue. ``force`` models a fill the venue made before it processed
        a cancel (the cancel/fill race), so it applies even to an order shown as canceled."""
        o = self.orders[client_order_id]
        if (
            o.status in (OrderStatus.CANCELED, OrderStatus.EXPIRED, OrderStatus.FILLED)
            and not force
        ):
            raise BrokerError(f"order {client_order_id} is {o.status}")
        ev = BrokerEvent(
            self._next("evt"),
            client_order_id,
            "FILL",
            at,
            exec_id=self._next("X"),
            quantity=quantity,
            price=price,
        )
        o.filled += quantity
        o.fills.append(ev)
        if o.status not in (OrderStatus.CANCELED, OrderStatus.EXPIRED):
            o.status = OrderStatus.FILLED if o.filled >= o.req.quantity else OrderStatus.PARTIAL
        return self._emit(ev)

    def expire(self, client_order_id: str, at: datetime) -> BrokerEvent:
        o = self.orders[client_order_id]
        o.status = OrderStatus.EXPIRED
        return self._emit(BrokerEvent(self._next("evt"), client_order_id, "EXPIRED", at))

    def foreign_fill(
        self, client_order_id: str, quantity: Decimal, price: Decimal, at: datetime
    ) -> BrokerEvent:
        """A fill for an order this system never created (manual trade, other app, lost ledger)."""
        return self._emit(
            BrokerEvent(
                self._next("evt"),
                client_order_id,
                "FILL",
                at,
                exec_id=self._next("X"),
                quantity=quantity,
                price=price,
            )
        )


def live_shaped(capabilities: BrokerCapabilities = PAPER_CAPABILITIES) -> BrokerCapabilities:
    """Test-only: the contract double presented as a non-simulated trade connection, so the live
    gates can be exercised end to end without any real broker."""
    return replace(capabilities, broker="contract-double-live-shape", simulated=False)
