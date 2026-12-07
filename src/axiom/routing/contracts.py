"""Typed order contracts: modes, order sheets with digests, approvals and broker capabilities."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from enum import StrEnum
from pathlib import Path
from typing import Any

from axiom.security.signing import canonical_json


class TenantMode(StrEnum):
    PRACTICE = "PRACTICE"  # simulated money, paper broker
    LIVE_OBSERVE = "LIVE_OBSERVE"  # reads verified live data and accounts; no orders of any kind
    LIVE_SHADOW = (
        "LIVE_SHADOW"  # full decision pipeline on live inputs; intended orders recorded only
    )
    LIVE_APPROVE = "LIVE_APPROVE"  # real orders, each approved by the user (hard default off)


DISPATCHING_MODES = frozenset({TenantMode.PRACTICE, TenantMode.LIVE_APPROVE})
LIVE_MODES = frozenset({TenantMode.LIVE_OBSERVE, TenantMode.LIVE_SHADOW, TenantMode.LIVE_APPROVE})


def mode_root(data_dir: Path, mode: TenantMode) -> Path:
    """Each mode keeps its own ledgers, outbox and idempotency keys in its own directory, so a
    Practice record cannot be read or replayed as a live one (and vice versa)."""
    return Path(data_dir) / "modes" / mode.value.lower()


class OrderType(StrEnum):
    MARKET = "MARKET"
    LIMIT = "LIMIT"


class TimeInForce(StrEnum):
    DAY = "DAY"
    GTC = "GTC"
    IOC = "IOC"


class OrderStatus(StrEnum):
    NEW = "NEW"  # recorded with an outbox entry; not sent
    SUBMITTING = "SUBMITTING"  # claimed by the dispatcher; request in flight
    OPEN = "OPEN"
    PARTIAL = "PARTIAL"
    FILLED = "FILLED"
    CANCEL_PENDING = "CANCEL_PENDING"
    CANCELED = "CANCELED"
    REJECTED = "REJECTED"  # refused by the broker
    VETOED = "VETOED"  # refused by the risk service before anything was sent
    EXPIRED = "EXPIRED"
    UNKNOWN = "UNKNOWN"  # outcome ambiguous: must be reconciled before any resend


TERMINAL = frozenset(
    {
        OrderStatus.FILLED,
        OrderStatus.CANCELED,
        OrderStatus.REJECTED,
        OrderStatus.VETOED,
        OrderStatus.EXPIRED,
    }
)
CAN_STILL_FILL = frozenset(
    {
        OrderStatus.SUBMITTING,
        OrderStatus.OPEN,
        OrderStatus.PARTIAL,
        OrderStatus.CANCEL_PENDING,
        OrderStatus.UNKNOWN,
    }
)


def _aware(dt: datetime, name: str) -> None:
    if dt.tzinfo is None or dt.utcoffset() is None:
        raise ValueError(f"{name} must be timezone-aware")


def _s(v: Any) -> Any:
    if isinstance(v, Decimal):
        return str(v)
    if isinstance(v, datetime):
        return v.isoformat()
    if isinstance(v, StrEnum):
        return v.value
    return v


@dataclass(frozen=True)
class OrderSheet:
    """Everything an approval is bound to. Changing any field changes the digest, and an approval
    for the old digest no longer authorizes anything."""

    tenant: str
    account: str
    mode: TenantMode
    instrument_id: str
    side: str  # BUY | SELL
    quantity: Decimal
    order_type: OrderType
    limit_price: Decimal | None
    time_in_force: TimeInForce
    currency: str
    expires_at: datetime
    model_id: str
    model_version: str
    policy_version: str
    data_snapshot: str  # id of the market-data snapshot the proposal used
    account_snapshot_version: int
    proposal_id: str
    reference_price: Decimal  # price the risk checks were computed against
    rule_id: str | None = None  # standing rule (Practice/shadow) or None for a one-off proposal
    rule_version: int | None = None
    leg: int = 0

    def __post_init__(self) -> None:
        _aware(self.expires_at, "expires_at")
        if self.side not in ("BUY", "SELL"):
            raise ValueError(f"side {self.side}")
        if self.quantity <= 0:
            raise ValueError("quantity must be positive")
        if self.order_type is OrderType.LIMIT and (
            self.limit_price is None or self.limit_price <= 0
        ):
            raise ValueError("a limit order needs a positive limit price")
        if self.order_type is OrderType.MARKET and self.limit_price is not None:
            raise ValueError("a market order has no limit price")

    def body(self) -> dict[str, Any]:
        return {k: _s(v) for k, v in self.__dict__.items()}

    @classmethod
    def from_body(cls, d: dict[str, Any]) -> OrderSheet:
        return cls(
            tenant=d["tenant"],
            account=d["account"],
            mode=TenantMode(d["mode"]),
            instrument_id=d["instrument_id"],
            side=d["side"],
            quantity=Decimal(d["quantity"]),
            order_type=OrderType(d["order_type"]),
            limit_price=None if d["limit_price"] is None else Decimal(d["limit_price"]),
            time_in_force=TimeInForce(d["time_in_force"]),
            currency=d["currency"],
            expires_at=datetime.fromisoformat(d["expires_at"]),
            model_id=d["model_id"],
            model_version=d["model_version"],
            policy_version=d["policy_version"],
            data_snapshot=d["data_snapshot"],
            account_snapshot_version=int(d["account_snapshot_version"]),
            proposal_id=d["proposal_id"],
            reference_price=Decimal(d["reference_price"]),
            rule_id=d["rule_id"],
            rule_version=d["rule_version"],
            leg=int(d["leg"]),
        )

    @property
    def digest(self) -> str:
        return hashlib.sha256(
            b"foldmark/order-sheet/v1\n" + canonical_json(self.body())
        ).hexdigest()

    @property
    def client_order_id(self) -> str:
        """Deterministic per (tenant, account, mode, sheet): a retried create cannot make a second
        order, and the broker sees the same id on every resend."""
        return "fm-" + self.digest[:28]

    @property
    def notional(self) -> Decimal:
        px = self.limit_price if self.limit_price is not None else self.reference_price
        return self.quantity * px


@dataclass(frozen=True)
class StepUp:
    """A fresh re-authentication (passkey or e-mail code) immediately before a live approval."""

    step_up_id: str
    tenant: str
    user: str
    method: str  # "passkey" | "email-code"
    verified_at: datetime

    def __post_init__(self) -> None:
        _aware(self.verified_at, "verified_at")


@dataclass(frozen=True)
class Approval:
    """A user's explicit approval of one exact order sheet (by digest)."""

    sheet_digest: str
    tenant: str
    account: str
    approved_by: str
    approved_at: datetime
    expires_at: datetime
    step_up_id: str | None  # id of a fresh re-authentication; required for LIVE_APPROVE
    channel: str  # "ui" (explicit button) | "practice-rule" (standing consent, Practice only)

    def __post_init__(self) -> None:
        _aware(self.approved_at, "approved_at")
        _aware(self.expires_at, "expires_at")
        if self.channel not in ("ui", "practice-rule"):
            raise ValueError(f"approval channel {self.channel}")

    def body(self) -> dict[str, Any]:
        return {k: _s(v) for k, v in self.__dict__.items()}


@dataclass(frozen=True)
class BrokerCapabilities:
    """What one integration and account can do, as verified from provider documentation and
    account metadata. Anything not listed is unsupported (fail closed)."""

    broker: str
    connection_scope: str  # READ | TRADE (a READ connection never gains trade scope via config)
    order_types: frozenset[OrderType] = field(default_factory=frozenset)
    time_in_force: frozenset[TimeInForce] = field(default_factory=frozenset)
    fractional: bool = False
    asset_classes: frozenset[str] = field(default_factory=frozenset)
    currencies: frozenset[str] = field(default_factory=frozenset)
    client_order_ids: bool = False  # broker de-duplicates on our client order id
    order_lookup: bool = False  # can look an order up by client order id (needed to reconcile)
    cancel: bool = False
    partial_fills_reported: bool = False
    max_orders_per_minute: int = 0
    production_approved: bool = False  # provider approved this integration for production use
    simulated: bool = True  # paper/contract double rather than a real broker
    verified_from: str = ""  # where these capabilities were confirmed

    def supports(self, sheet: OrderSheet, asset_class: str) -> list[str]:
        """Empty when the sheet is within capabilities; otherwise one reason per gap."""
        gaps = []
        if self.connection_scope != "TRADE":
            gaps.append(f"{self.broker} connection is {self.connection_scope}-only")
        if sheet.order_type not in self.order_types:
            gaps.append(f"{sheet.order_type} orders unsupported")
        if sheet.time_in_force not in self.time_in_force:
            gaps.append(f"{sheet.time_in_force} unsupported")
        if sheet.quantity != sheet.quantity.to_integral_value() and not self.fractional:
            gaps.append("fractional quantity unsupported")
        if asset_class not in self.asset_classes:
            gaps.append(f"{asset_class} unsupported")
        if sheet.currency not in self.currencies:
            gaps.append(f"{sheet.currency} unsupported")
        if not (self.client_order_ids and self.order_lookup):
            gaps.append("no client-order-id de-duplication and lookup: unsafe to retry")
        return gaps
