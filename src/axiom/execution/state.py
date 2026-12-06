"""Account state as a pure fold over ledger events (event sourcing).

Nothing mutates account state except ``apply``. Replay from the ledger therefore reproduces the
state exactly, which is what restart and reconciliation rely on. Cash is kept per currency in three
buckets: ``available`` (settled, spendable), ``reserved`` (held for open buy orders) and
``unsettled`` (sale proceeds awaiting settlement). Amounts are Decimal cents.
"""

from __future__ import annotations

import copy
import hashlib
import json
from dataclasses import asdict, dataclass, field
from decimal import Decimal
from enum import StrEnum
from typing import Any

from axiom.execution.money import CENT, cents, fx_leg


class Mode(StrEnum):
    """Ledger modes. There is deliberately no LIVE member: live execution is not representable."""

    DEMO = "DEMO"
    PRACTICE = "PRACTICE"


class OrderStatus(StrEnum):
    PENDING = "PENDING"
    OPEN = "OPEN"
    PARTIAL = "PARTIAL"
    FILLED = "FILLED"
    CANCEL_PENDING = "CANCEL_PENDING"
    CANCELED = "CANCELED"
    REJECTED = "REJECTED"
    EXPIRED = "EXPIRED"
    UNKNOWN = "UNKNOWN"


TERMINAL = {OrderStatus.FILLED, OrderStatus.CANCELED, OrderStatus.REJECTED, OrderStatus.EXPIRED}
ALLOWED: dict[OrderStatus, set[OrderStatus]] = {
    OrderStatus.PENDING: {OrderStatus.OPEN, OrderStatus.REJECTED, OrderStatus.UNKNOWN},
    OrderStatus.OPEN: {
        OrderStatus.PARTIAL,
        OrderStatus.FILLED,
        OrderStatus.CANCEL_PENDING,
        OrderStatus.EXPIRED,
        OrderStatus.REJECTED,
        OrderStatus.UNKNOWN,
    },
    # PARTIAL -> CANCELED: the remainder is cancelled (user request processed, or an execution-stage
    # veto such as a pause); fills already made stand.
    OrderStatus.PARTIAL: {
        OrderStatus.PARTIAL,
        OrderStatus.FILLED,
        OrderStatus.CANCEL_PENDING,
        OrderStatus.CANCELED,
        OrderStatus.EXPIRED,
        OrderStatus.UNKNOWN,
    },
    # A fill can race a cancel request: cancelling the remainder never undoes fills.
    OrderStatus.CANCEL_PENDING: {
        OrderStatus.CANCELED,
        OrderStatus.PARTIAL,
        OrderStatus.FILLED,
        OrderStatus.UNKNOWN,
    },
    OrderStatus.UNKNOWN: set(OrderStatus) - {OrderStatus.UNKNOWN},  # leaves only via reconciliation
}
for _t in TERMINAL:
    ALLOWED[_t] = set()


class InvariantError(RuntimeError):
    """A ledger event would break an accounting invariant: fail closed."""


@dataclass
class CashBucket:
    available: Decimal = Decimal("0.00")
    reserved: Decimal = Decimal("0.00")
    unsettled: Decimal = Decimal("0.00")


@dataclass
class OrderRecord:
    order_id: str
    instrument_id: str
    side: str  # BUY | SELL
    currency: str
    quantity: str | None  # shares (SELL, or BUY by quantity)
    notional: str | None  # BUY by notional (fractional-eligible instruments)
    status: str
    filled_qty: str = "0"
    filled_value: str = "0.00"
    reserve_remaining: str = "0.00"
    submitted_at: str = ""
    expires_at: str = ""
    plan_id: str | None = None
    decision_id: str | None = None
    rule_id: str | None = None
    rule_version: int | None = None
    history: list[str] = field(default_factory=list)


@dataclass
class AccountState:
    account_id: str
    tenant: str
    mode: str
    base_currency: str = "CAD"
    version: int = 0
    cash: dict[str, CashBucket] = field(default_factory=dict)
    positions: dict[str, str] = field(default_factory=dict)  # instrument_id -> Decimal str
    orders: dict[str, OrderRecord] = field(default_factory=dict)
    settlements: list[dict[str, str]] = field(default_factory=list)  # pending sale proceeds
    rules: dict[str, dict[str, Any]] = field(default_factory=dict)
    plans: dict[str, dict[str, Any]] = field(default_factory=dict)
    paused: bool = False
    fees: dict[str, str] = field(default_factory=dict)
    deposits: dict[str, str] = field(default_factory=dict)
    opened: bool = False

    # -- helpers -----------------------------------------------------------------------------
    def bucket(self, ccy: str) -> CashBucket:
        """Read-only view of a currency's cash (never creates a bucket: reads must not change state)."""
        b = self.cash.get(ccy)
        return CashBucket(b.available, b.reserved, b.unsettled) if b else CashBucket()

    def _wallet(self, ccy: str) -> CashBucket:
        """Mutable bucket, for ``apply`` only."""
        return self.cash.setdefault(ccy, CashBucket())

    def qty(self, instrument_id: str) -> Decimal:
        return Decimal(self.positions.get(instrument_id, "0"))

    def canonical(self) -> dict[str, Any]:
        d = asdict(self)
        d["cash"] = {
            k: {kk: str(vv) for kk, vv in asdict(v).items()} for k, v in sorted(self.cash.items())
        }
        return json.loads(json.dumps(d, sort_keys=True, default=str))

    def state_hash(self) -> str:
        return hashlib.sha256(json.dumps(self.canonical(), sort_keys=True).encode()).hexdigest()


def _add(d: dict[str, str], k: str, x: Decimal) -> None:
    d[k] = str(Decimal(d.get(k, "0")) + x)


def _transition(o: OrderRecord, new: OrderStatus) -> None:
    cur = OrderStatus(o.status)
    if new not in ALLOWED[cur]:
        raise InvariantError(f"order {o.order_id}: illegal transition {cur} -> {new}")
    o.status = new.value
    o.history.append(new.value)


def _release_reserve(st: AccountState, o: OrderRecord) -> None:
    r = Decimal(o.reserve_remaining)
    if r:
        b = st._wallet(o.currency)
        b.reserved -= r
        b.available += r
        o.reserve_remaining = "0.00"


def _check_nonnegative(st: AccountState) -> None:
    for ccy, b in st.cash.items():
        for name in ("available", "reserved", "unsettled"):
            v = getattr(b, name)
            if v < 0:
                raise InvariantError(f"{ccy} {name} would be negative ({v})")
            if v != v.quantize(CENT):
                raise InvariantError(f"{ccy} {name} not in cents ({v})")
    for iid, q in st.positions.items():
        if Decimal(q) < 0:
            raise InvariantError(f"short position in {iid} (long-only ledger)")


def apply(state: AccountState, event: dict[str, Any]) -> AccountState:
    """Return the state after ``event``. Raises InvariantError rather than producing bad state."""
    st = copy.deepcopy(state)
    k = event["kind"]
    p = event["payload"]
    D = Decimal
    if k != "ACCOUNT_OPENED" and not st.opened:
        raise InvariantError("event before ACCOUNT_OPENED")
    if k == "ACCOUNT_OPENED":
        if st.opened:
            raise InvariantError("account opened twice")
        try:
            Mode(st.mode)
        except ValueError as e:
            raise InvariantError(
                f"mode {st.mode!r} is not representable (DEMO and PRACTICE only)"
            ) from e
        st.opened = True
        st.base_currency = p["base_currency"]
    elif k == "DEPOSIT":
        amt = D(p["amount"])
        if amt <= 0:
            raise InvariantError("deposit must be positive")
        st._wallet(p["currency"]).available += amt
        _add(st.deposits, p["currency"], amt)
    elif k == "SAMPLE_PORTFOLIO_SEEDED":
        if st.positions or any(b.available or b.reserved or b.unsettled for b in st.cash.values()):
            raise InvariantError("sample portfolio can only seed an empty account")
        for iid, q in p["positions"].items():
            st.positions[iid] = q
        for ccy, amt in p.get("cash", {}).items():
            st._wallet(ccy).available += D(amt)
            _add(st.deposits, ccy, D(amt))
    elif k == "RULE_CONSENTED":
        prev = st.rules.get(p["rule_id"])
        if prev and int(p["version"]) <= int(prev["version"]):
            raise InvariantError("rule consent must increase the version")
        st.rules[p["rule_id"]] = {**p, "status": "ACTIVE"}
    elif k == "RULE_REVOKED":
        st.rules[p["rule_id"]]["status"] = "REVOKED"
    elif k == "ACCOUNT_PAUSED":
        st.paused = True
    elif k == "ACCOUNT_RESUMED":
        st.paused = False
    elif k in ("DECISION_RECORDED", "POLICY_BLOCKED", "PLAN_NOTE", "NO_FILL"):
        pass  # audit-only events: no balance effect
    elif k == "PLAN_CREATED":
        st.plans[p["plan_id"]] = {**p, "status": "ACTIVE", "done": []}
    elif k == "PLAN_STEP_DONE":
        st.plans[p["plan_id"]]["done"].append(p["step"])
        if p.get("plan_status"):
            st.plans[p["plan_id"]]["status"] = p["plan_status"]
    elif k == "ORDER_SUBMITTED":
        if p["order_id"] in st.orders:
            raise InvariantError("duplicate order id")
        st.orders[p["order_id"]] = OrderRecord(
            order_id=p["order_id"],
            instrument_id=p["instrument_id"],
            side=p["side"],
            currency=p["currency"],
            quantity=p.get("quantity"),
            notional=p.get("notional"),
            status=OrderStatus.PENDING.value,
            submitted_at=event["occurred_at"],
            expires_at=p["expires_at"],
            plan_id=p.get("plan_id"),
            decision_id=p.get("decision_id"),
            rule_id=p.get("rule_id"),
            rule_version=p.get("rule_version"),
            history=[OrderStatus.PENDING.value],
        )
    elif k == "ORDER_ACCEPTED":
        o = st.orders[p["order_id"]]
        _transition(o, OrderStatus.OPEN)
        r = D(p["reserve"])
        if r:
            b = st._wallet(o.currency)
            b.available -= r
            b.reserved += r
            o.reserve_remaining = str(r)
    elif k == "ORDER_REJECTED":
        o = st.orders[p["order_id"]]
        _transition(o, OrderStatus.REJECTED)
        _release_reserve(st, o)
    elif k == "ORDER_STATUS":
        o = st.orders[p["order_id"]]
        new = OrderStatus(p["status"])
        _transition(o, new)
        if new in TERMINAL:
            _release_reserve(st, o)
    elif k == "FILL":
        o = st.orders[p["order_id"]]
        qty, price = D(p["quantity"]), D(p["price"])
        value = cents(qty * price)
        if value != D(p["value"]):
            raise InvariantError("fill value must equal quantity x price in cents")
        commission = D(p["commission"])
        b = st._wallet(o.currency)
        if o.side == "BUY":
            cost = value + commission
            from_reserve = min(cost, D(o.reserve_remaining))
            b.reserved -= from_reserve
            o.reserve_remaining = str(D(o.reserve_remaining) - from_reserve)
            b.available -= cost - from_reserve
            st.positions[o.instrument_id] = str(st.qty(o.instrument_id) + qty)
        else:
            if qty > st.qty(o.instrument_id):
                raise InvariantError("sell exceeds position")
            st.positions[o.instrument_id] = str(st.qty(o.instrument_id) - qty)
            proceeds = value - commission
            b.unsettled += proceeds
            st.settlements.append(
                {
                    "order_id": o.order_id,
                    "currency": o.currency,
                    "amount": str(proceeds),
                    "settle_date": p["settle_date"],
                    "fill_id": p["fill_id"],
                }
            )
        if commission:
            _add(st.fees, o.currency, commission)
        o.filled_qty = str(D(o.filled_qty) + qty)
        o.filled_value = str(D(o.filled_value) + value)
        _transition(o, OrderStatus(p["status_after"]))
        if OrderStatus(o.status) in TERMINAL:
            _release_reserve(st, o)
        if o.instrument_id in st.positions and st.qty(o.instrument_id) == 0:
            st.positions.pop(o.instrument_id)
    elif k == "SETTLEMENT":
        match = [s for s in st.settlements if s["fill_id"] == p["fill_id"]]
        if len(match) != 1:
            raise InvariantError(f"settlement for unknown fill {p['fill_id']}")
        s = match[0]
        b = st._wallet(s["currency"])
        b.unsettled -= D(s["amount"])
        b.available += D(s["amount"])
        st.settlements.remove(s)
    elif k == "FX_CONVERTED":
        if p.get("rate_quote") != "CAD_PER_USD" or p["fee_currency"] != "CAD":
            raise InvariantError("FX: rate must be CAD per USD and the fee charged in CAD")
        try:
            expected = fx_leg(
                p["from_currency"], p["to_currency"], D(p["from_amount"]), D(p["rate"]), D(p["fee"])
            )
        except TypeError as e:
            raise InvariantError(f"FX: {e}") from e
        if D(p["to_amount"]) != expected or expected <= 0:
            raise InvariantError("FX: to_amount must equal the converted amount net of the CAD fee")
        src, dst = st._wallet(p["from_currency"]), st._wallet(p["to_currency"])
        src.available -= D(p["from_amount"])
        dst.available += D(p["to_amount"])
        _add(st.fees, p["fee_currency"], D(p["fee"]))
    else:
        raise InvariantError(f"unknown event kind {k}")
    st.version += 1
    _check_nonnegative(st)
    return st


def replay(account_id: str, tenant: str, mode: str, events: list[dict[str, Any]]) -> AccountState:
    st = AccountState(account_id=account_id, tenant=tenant, mode=mode)
    for e in events:
        st = apply(st, e)
    return st
