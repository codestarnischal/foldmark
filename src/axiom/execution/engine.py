"""Practice engine: commands, paper simulator, settlement, FX and multi-leg plans.

Execution invariants (BUILD_SPEC §5):
* An order fills only on the first eligible price event strictly after its submission (no
  same-close execution). Fills use the event's close adjusted adversely by spread + slippage and
  rounded adversely to the tick; never bar extremes. Volume participation caps fill size, so
  thin instruments fill partially.
* The policy gate runs at proposal and again at the execution boundary (the simulated fill), with
  the event's real values. A veto rejects an unfilled order or cancels the remainder of a partly
  filled one; fills already made stand.
* Every command first processes simulator events already due before its own time ("catch-up"),
  so the ledger stays in time order and a command can never strand an earlier settlement or fill.
* Sale proceeds are unsettled until T+N sessions; a plan leg that needs cash waits for settlement.
* Every effect has a deterministic idempotency key, and order ids derive from it, so re-running
  ``advance`` (for example after a restart) cannot duplicate a fill, settlement, expiry or step.
"""

from __future__ import annotations

import dataclasses
import hashlib
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any

from axiom.execution import policy as pol
from axiom.execution.fixtures import ET, Bar, MarketStream, close_time, open_time
from axiom.execution.ledger import ConcurrencyError, Ledger
from axiom.execution.money import CENT, cents, floor_qty, fx_fee_base_cad, fx_leg, round_price
from axiom.execution.state import TERMINAL, AccountState, OrderRecord, OrderStatus

BPS = Decimal("0.0001")


class EngineError(RuntimeError):
    pass


@dataclass(frozen=True)
class CostConfig:
    """Fixture cost assumptions (explicit, not verified broker capabilities)."""

    half_spread_bps: dict[str, Decimal] = field(
        default_factory=lambda: {"ETF": Decimal("0"), "EQUITY": Decimal("4")}
    )
    slippage_bps: dict[str, Decimal] = field(
        default_factory=lambda: {"ETF": Decimal("0"), "EQUITY": Decimal("10")}
    )
    commission: Decimal = Decimal("0.00")  # per fill, instrument currency
    fx_fee_rate: Decimal = Decimal("0.0010")  # 0.10% of the CAD amount ...
    fx_min_fee_cad: Decimal = Decimal("0.30")  # ... with a CAD 0.30 minimum
    participation: Decimal = Decimal("0.10")  # max fraction of an event's volume
    reserve_buffer: Decimal = Decimal("0.02")  # extra cash held for quantity buys
    settlement_sessions: int = 1  # T+1 (Canadian and US equities since 2024-05)

    def side_cost_bps(self, asset_class: str) -> Decimal:
        return self.half_spread_bps[asset_class] + self.slippage_bps[asset_class]

    def fx_fee(self, cad_amount: Decimal) -> Decimal:
        return max(self.fx_min_fee_cad, cents(abs(cad_amount) * self.fx_fee_rate))


def _key(*parts: object) -> str:
    return ":".join(str(p) for p in parts)


def _order_id(tenant: str, account: str, mode: str, key: str) -> str:
    return "ord-" + hashlib.sha256(f"{tenant}|{account}|{mode}|{key}".encode()).hexdigest()[:12]


class PracticeEngine:
    def __init__(
        self,
        ledger: Ledger,
        market: MarketStream,
        costs: CostConfig | None = None,
        data_evidence: str = "SYNTHETIC",
        limits: pol.PolicyLimits | None = None,
    ) -> None:
        self.ledger = ledger
        self.market = market
        self.costs = costs or CostConfig()
        self.evidence = data_evidence
        self.limits = limits or pol.PolicyLimits()
        self._states: dict[tuple[str, str], AccountState] = {}
        self._busy: set[tuple[str, str]] = set()  # accounts inside advance (no nested catch-up)

    # -- state -------------------------------------------------------------------------------
    def state(self, tenant: str, account: str) -> AccountState:
        k = (tenant, account)
        if k not in self._states:
            self._states[k] = self.ledger.load(tenant, account)  # replay + reconcile on start-up
        return self._states[k]

    def _commit(
        self,
        st: AccountState,
        drafts: list[tuple[str, dict[str, Any]]],
        at: datetime,
        key: str | None,
    ) -> tuple[AccountState, list[dict[str, Any]], bool]:
        evs = self.ledger.events(st.tenant, st.account_id) if st.opened else []
        if evs and datetime.fromisoformat(evs[-1]["occurred_at"]) > at:
            raise EngineError(
                f"refusing to back-date: {at.isoformat()} < last event {evs[-1]['occurred_at']}"
            )
        try:
            new, written, replayed = self.ledger.append(
                st, drafts, occurred_at=at, idempotency_key=key
            )
        except ConcurrencyError:
            self._states.pop((st.tenant, st.account_id), None)  # stale cache: reload next time
            raise
        self._states[(st.tenant, st.account_id)] = new
        return new, written, replayed

    @contextmanager
    def _advancing(self, tenant: str, account: str) -> Iterator[None]:
        k = (tenant, account)
        outer = k not in self._busy
        self._busy.add(k)
        try:
            yield
        finally:
            if outer:
                self._busy.discard(k)

    def catch_up(self, tenant: str, account: str, at: datetime) -> AccountState:
        """Process simulator events due at or before ``at`` (no-op inside ``advance``)."""
        if (tenant, account) in self._busy:
            return self.state(tenant, account)
        return self.advance(tenant, account, at)

    # -- account commands --------------------------------------------------------------------
    def open_account(
        self, tenant: str, account: str, mode: str, at: datetime, base: str = "CAD"
    ) -> AccountState:
        existing = [m for t, a, m in self.ledger.accounts() if (t, a) == (tenant, account)]
        if existing:
            if existing[0] != mode:
                raise EngineError(f"account {account} already exists in {existing[0]} mode")
            return self.state(tenant, account)  # idempotent retry
        st = AccountState(account_id=account, tenant=tenant, mode=mode)
        return self._commit(
            st, [("ACCOUNT_OPENED", {"base_currency": base})], at, _key("open", account)
        )[0]

    def deposit(
        self, tenant: str, account: str, currency: str, amount: Decimal, at: datetime, key: str
    ) -> AccountState:
        st = self.catch_up(tenant, account, at)
        return self._commit(
            st, [("DEPOSIT", {"currency": currency, "amount": str(cents(amount))})], at, key
        )[0]

    def seed_sample(
        self,
        tenant: str,
        account: str,
        positions: dict[str, Decimal],
        cash: dict[str, Decimal],
        at: datetime,
    ) -> AccountState:
        st = self.catch_up(tenant, account, at)
        payload = {
            "positions": {k: str(v) for k, v in positions.items()},
            "cash": {k: str(cents(v)) for k, v in cash.items()},
            "label": "SAMPLE (not real holdings)",
        }
        return self._commit(st, [("SAMPLE_PORTFOLIO_SEEDED", payload)], at, _key("seed", account))[
            0
        ]

    def consent_rule(
        self,
        tenant: str,
        account: str,
        rule_id: str,
        version: int,
        params: dict[str, Any],
        expires_at: datetime,
        at: datetime,
        approval: str = "AUTOMATIC",
    ) -> AccountState:
        st = self.catch_up(tenant, account, at)
        payload = {
            "rule_id": rule_id,
            "version": version,
            "params": params,
            "approval": approval,
            "expires_at": expires_at.isoformat(),
            "mode": st.mode,
        }
        return self._commit(
            st, [("RULE_CONSENTED", payload)], at, _key("consent", account, rule_id, version)
        )[0]

    def revoke_rule(self, tenant: str, account: str, rule_id: str, at: datetime) -> AccountState:
        st = self.catch_up(tenant, account, at)
        return self._commit(st, [("RULE_REVOKED", {"rule_id": rule_id})], at, None)[0]

    def pause(self, tenant: str, account: str, at: datetime) -> AccountState:
        st = self.catch_up(tenant, account, at)
        return self._commit(st, [("ACCOUNT_PAUSED", {})], at, None)[0]

    def resume(self, tenant: str, account: str, at: datetime) -> AccountState:
        """Resume, then run plan legs that were waiting on the pause at the resume time."""
        st = self.catch_up(tenant, account, at)
        self._commit(st, [("ACCOUNT_RESUMED", {})], at, None)
        with self._advancing(tenant, account):
            self._advance_plans(tenant, account, at)
        return self.state(tenant, account)

    def record(
        self,
        tenant: str,
        account: str,
        drafts: list[tuple[str, dict[str, Any]]],
        at: datetime,
        key: str | None,
    ) -> AccountState:
        """Append audit records (e.g. a decision) after catching up to ``at``."""
        st = self.catch_up(tenant, account, at)
        return self._commit(st, drafts, at, key)[0]

    # -- market helpers ------------------------------------------------------------------------
    def quote(self, instrument_id: str, at: datetime) -> tuple[Bar | None, int | None]:
        b = self.market.latest_bar(instrument_id, at)
        return (b, None) if b is None else (b, self.market.sessions_old(b.session_date, at))

    def fx_rate(self, at: datetime) -> tuple[Decimal | None, int | None]:
        """USDCAD (CAD per USD) visible at ``at`` and its age in Toronto sessions."""
        fx = self.market.latest_fx(at)
        if fx is None:
            return None, None
        obs = datetime.fromisoformat(fx.observed_at).astimezone(ET)
        return fx.rate, self.market.sessions_old(obs.date(), at)

    def to_base(self, ccy: str, amount: Decimal, at: datetime) -> Decimal:
        if ccy == "CAD":
            return amount
        rate, _ = self.fx_rate(at)
        if rate is None:
            raise EngineError("no FX rate available")
        return amount * rate

    def valuation(self, st: AccountState, at: datetime) -> dict[str, Any]:
        """CAD valuation at ``at`` from point-in-time quotes (marks are closes, not fills)."""
        rate, fx_age = self.fx_rate(at)
        lines: list[dict[str, Any]] = []
        total = Decimal(0)
        for iid in sorted(st.positions):
            q = st.qty(iid)
            bar, age = self.quote(iid, at)
            if bar is None:
                raise EngineError(f"cannot value {iid}: no quote")
            ccy = self.market.instruments[iid].currency.value
            local = q * bar.close
            base = cents(self.to_base(ccy, local, at))
            total += base
            lines.append(
                {
                    "instrument_id": iid,
                    "quantity": str(q),
                    "price": str(bar.close),
                    "currency": ccy,
                    "value_local": str(cents(local)),
                    "value_cad": str(base),
                    "price_date": bar.session_date.isoformat(),
                    "age_sessions": age,
                }
            )
        cash = {}
        for ccy, b in sorted(st.cash.items()):
            amt = b.available + b.reserved + b.unsettled
            base = cents(self.to_base(ccy, amt, at))
            total += base
            cash[ccy] = {
                "available": str(b.available),
                "reserved": str(b.reserved),
                "unsettled": str(b.unsettled),
                "value_cad": str(base),
            }
        for ln in lines:
            ln["weight"] = (
                str((Decimal(ln["value_cad"]) / total).quantize(Decimal("0.000001")))
                if total
                else "0"
            )
        return {
            "as_of": at.isoformat(),
            "total_cad": str(cents(total)),
            "positions": lines,
            "cash": cash,
            "fx_usdcad": str(rate) if rate is not None else None,
            "fx_age_sessions": fx_age,
            "data_evidence": self.evidence,
        }

    def est_fill_price(self, instrument_id: str, side: str, ref: Decimal) -> Decimal:
        ins = self.market.instruments[instrument_id]
        adj = self.costs.side_cost_bps(ins.asset_class) * BPS
        raw = ref * (1 + adj) if side == "BUY" else ref * (1 - adj)
        return round_price(raw, ins.tick, adverse_for=side)

    def _equity(self, st: AccountState, at: datetime) -> Decimal | None:
        """CAD equity for the position-weight check, or None when it cannot be valued."""
        if not (st.positions or st.cash):
            return Decimal(0)
        try:
            return Decimal(self.valuation(st, at)["total_cad"])
        except EngineError:
            return None

    @staticmethod
    def _require_equity(res: pol.PolicyResult, equity: Decimal | None) -> Decimal:
        """Fail closed: a buy whose weight limit cannot be evaluated is vetoed."""
        if equity is None:
            res.approved = False
            res.reasons.append(
                (
                    pol.Reason.DATA_UNAVAILABLE.value,
                    "portfolio cannot be valued for the weight limit",
                )
            )
            return Decimal(0)
        return equity

    # -- orders --------------------------------------------------------------------------------
    def submit(
        self, tenant: str, account: str, intent: pol.OrderIntent, at: datetime, key: str
    ) -> tuple[str | None, pol.PolicyResult]:
        """Policy-checked submission. A veto records POLICY_BLOCKED and creates no order."""
        st = self.catch_up(tenant, account, at)
        prior = self.ledger.find_command(tenant, st.mode, key)
        if prior is not None:  # idempotent retry: report the original outcome
            self.ledger.check_replay(st, prior, None)
            sub = [e for e in prior if e["kind"] == "ORDER_SUBMITTED"]
            blk = [e for e in prior if e["kind"] == "POLICY_BLOCKED"]
            if sub:
                return sub[0]["payload"]["order_id"], pol.PolicyResult(True)
            if blk:
                return None, pol.PolicyResult(
                    False, [(r[0], r[1]) for r in blk[0]["payload"]["reasons"]]
                )
            raise EngineError(f"idempotency key {key} belongs to a different command")
        ins = self.market.instruments[intent.instrument_id]
        bar, age = self.quote(intent.instrument_id, at)
        _, fx_age = self.fx_rate(at)
        needs_fx = ins.currency.value != st.base_currency
        equity = self._equity(st, at) if intent.side == "BUY" else Decimal(0)
        local_value = (
            intent.notional
            if intent.notional is not None
            else (intent.quantity or Decimal(0)) * intent.est_price
        )
        order_value = self.to_base(ins.currency.value, local_value, at)
        held = self.to_base(
            ins.currency.value,
            st.qty(intent.instrument_id) * (bar.close if bar else Decimal(0)),
            at,
        )
        res = pol.check(
            st,
            intent,
            now=at,
            quote_age_sessions=age,
            fx_age_sessions=fx_age,
            needs_fx=needs_fx,
            equity_base=equity or Decimal(0),
            order_value_base=order_value,
            position_value_after_base=held
            + (order_value if intent.side == "BUY" else -order_value),
            stage="proposal",
            limits=self.limits,
        )
        self._require_equity(res, equity)
        if not res.approved:
            payload = {
                "instrument_id": intent.instrument_id,
                "side": intent.side,
                "stage": "proposal",
                "reasons": [list(r) for r in res.reasons],
                "decision_id": intent.decision_id,
                "plan_id": intent.plan_id,
            }
            self._commit(st, [("POLICY_BLOCKED", payload)], at, key)
            return None, res
        oid = _order_id(tenant, account, st.mode, key)
        if intent.side == "BUY":
            if intent.notional is not None:
                reserve = cents(intent.notional)
            else:
                want = (
                    (intent.quantity or Decimal(0))
                    * intent.est_price
                    * (1 + self.costs.reserve_buffer)
                )
                want = (want / CENT).to_integral_value(
                    rounding="ROUND_CEILING"
                ) * CENT + self.costs.commission
                reserve = min(want, st.bucket(ins.currency.value).available)
        else:
            reserve = Decimal("0.00")
        drafts: list[tuple[str, dict[str, Any]]] = [
            (
                "ORDER_SUBMITTED",
                {
                    "order_id": oid,
                    "instrument_id": intent.instrument_id,
                    "side": intent.side,
                    "currency": ins.currency.value,
                    "quantity": str(intent.quantity) if intent.quantity is not None else None,
                    "notional": str(cents(intent.notional))
                    if intent.notional is not None
                    else None,
                    "est_price": str(intent.est_price),
                    "expires_at": intent.expires_at.isoformat(),
                    "plan_id": intent.plan_id,
                    "decision_id": intent.decision_id,
                    "rule_id": intent.rule_id,
                    "rule_version": intent.rule_version,
                    "model_id": intent.model_id,
                    "policy": "approved",
                    "mode": st.mode,
                },
            ),
            ("ORDER_ACCEPTED", {"order_id": oid, "reserve": str(reserve)}),
        ]
        self._commit(st, drafts, at, key)
        return oid, res

    def cancel(
        self, tenant: str, account: str, order_id: str, at: datetime, key: str
    ) -> AccountState:
        """Request cancellation at ``at``. Events due before ``at`` are processed first, so a fill
        that already happened stands; the remainder is cancelled at the request time."""
        st = self.catch_up(tenant, account, at)
        o = st.orders[order_id]
        if OrderStatus(o.status) in TERMINAL or o.status == OrderStatus.CANCEL_PENDING:
            return st
        drafts = [
            (
                "ORDER_STATUS",
                {"order_id": order_id, "status": "CANCEL_PENDING", "reason": "user request"},
            )
        ]
        return self._commit(st, drafts, at, key)[0]

    # -- simulation ----------------------------------------------------------------------------
    def _order_events(self, st: AccountState, order_id: str) -> list[dict[str, Any]]:
        return [
            e
            for e in self.ledger.events(st.tenant, st.account_id)
            if e["payload"].get("order_id") == order_id
        ]

    def _next_bar(self, st: AccountState, o: OrderRecord) -> Bar | None:
        """First price event strictly after submission and after this order's last processed event."""
        after = datetime.fromisoformat(o.submitted_at)
        seen = [e for e in self._order_events(st, o.order_id) if e["kind"] in ("FILL", "NO_FILL")]
        if seen:
            after = max(after, datetime.fromisoformat(seen[-1]["payload"]["event_observed_at"]))
        for b in self.market.bars.get(o.instrument_id, []):
            if b.observed_at > after:
                return b
        return None

    def _cancel_requested_at(self, st: AccountState, o: OrderRecord) -> datetime:
        req = [
            e
            for e in self._order_events(st, o.order_id)
            if e["kind"] == "ORDER_STATUS" and e["payload"]["status"] == "CANCEL_PENDING"
        ]
        return (
            datetime.fromisoformat(req[-1]["occurred_at"])
            if req
            else datetime.fromisoformat(o.submitted_at)
        )

    def _settle_date(self, d: Any) -> Any:
        i = self.market.session_index(d) + self.costs.settlement_sessions
        if i >= len(self.market.session_dates):
            raise EngineError("settlement date beyond the fixture calendar")
        return self.market.session_dates[i]

    def advance(self, tenant: str, account: str, until: datetime) -> AccountState:
        """Process every due event up to ``until`` in time order (safe to re-run)."""
        with self._advancing(tenant, account):
            for _ in range(10_000):
                st = self.state(tenant, account)
                items: list[tuple[datetime, int, str, Any]] = []
                for s in st.settlements:
                    t = open_time(datetime.fromisoformat(s["settle_date"]).date())
                    items.append((t, 0, "settle", s))
                for o in st.orders.values():
                    status = OrderStatus(o.status)
                    if status in TERMINAL:
                        continue
                    if status == OrderStatus.CANCEL_PENDING:
                        items.append((self._cancel_requested_at(st, o), 1, "cancel", o))
                        continue
                    exp = datetime.fromisoformat(o.expires_at)
                    b = self._next_bar(st, o)
                    if b is None or b.observed_at > exp:
                        items.append((exp, 2, "expire", o))
                    else:
                        items.append((b.observed_at, 3, "fill", (o, b)))
                items = [it for it in items if it[0] <= until]
                if not items:
                    self._advance_plans(tenant, account, until)
                    return self.state(tenant, account)
                t, _, kind, obj = min(items, key=lambda x: (x[0], x[1]))
                self._advance_plans(tenant, account, t)  # plan steps due before this item
                st = self.state(tenant, account)
                t_commit = max(t, self._last_time(st))
                if kind == "settle":
                    self._commit(
                        st,
                        [("SETTLEMENT", {"fill_id": obj["fill_id"]})],
                        t_commit,
                        _key("settle", obj["fill_id"]),
                    )
                elif kind == "cancel":
                    self._commit(
                        st,
                        [
                            (
                                "ORDER_STATUS",
                                {
                                    "order_id": obj.order_id,
                                    "status": "CANCELED",
                                    "reason": "remaining quantity cancelled",
                                },
                            )
                        ],
                        t_commit,
                        _key("cancelled", obj.order_id),
                    )
                elif kind == "expire":
                    self._commit(
                        st,
                        [
                            (
                                "ORDER_STATUS",
                                {
                                    "order_id": obj.order_id,
                                    "status": "EXPIRED",
                                    "reason": pol.Reason.STALE_QUOTE.value
                                    + ": no eligible price event before expiry",
                                },
                            )
                        ],
                        t_commit,
                        _key("expire", obj.order_id),
                    )
                else:
                    self._fill(st, *obj)
                self._advance_plans(tenant, account, t)
            raise EngineError("advance did not converge")

    def _last_time(self, st: AccountState) -> datetime:
        evs = self.ledger.events(st.tenant, st.account_id)
        return datetime.fromisoformat(evs[-1]["occurred_at"])

    def _end_order(
        self, st: AccountState, o: OrderRecord, t: datetime, key: str, reasons: list[list[str]]
    ) -> None:
        """Execution-stage stop: reject an unfilled order, or cancel a partly filled remainder."""
        if Decimal(o.filled_qty) > 0:
            drafts: list[tuple[str, dict[str, Any]]] = [
                (
                    "ORDER_STATUS",
                    {
                        "order_id": o.order_id,
                        "status": "CANCELED",
                        "reason": "remaining quantity cancelled at execution: "
                        + ", ".join(r[0] for r in reasons),
                        "reasons": reasons,
                    },
                )
            ]
        else:
            drafts = [
                (
                    "ORDER_REJECTED",
                    {"order_id": o.order_id, "stage": "execution", "reasons": reasons},
                )
            ]
        self._commit(st, drafts, max(t, self._last_time(st)), key)

    def _fill(self, st: AccountState, o: OrderRecord, bar: Bar) -> None:
        t = bar.observed_at
        key = _key("fill", o.order_id, bar.session)
        ins = self.market.instruments[o.instrument_id]
        ccy = ins.currency.value
        price = self.est_fill_price(o.instrument_id, o.side, bar.close)
        cap = floor_qty(Decimal(bar.volume) * self.costs.participation, ins.fractional)
        b = st.bucket(o.currency)
        fee = self.costs.commission
        # Commissions already paid by this order's earlier fills (a notional includes them).
        paid = sum(
            (
                Decimal(e["payload"]["commission"])
                for e in self._order_events(st, o.order_id)
                if e["kind"] == "FILL"
            ),
            Decimal("0.00"),
        )
        if o.side == "BUY":
            spend = Decimal(o.reserve_remaining) + b.available - fee
            rule = st.rules.get(o.rule_id or "")
            if rule is not None and "max_order_value" in rule["params"]:
                # Clip to the consented per-order limit at the actual execution price.
                limit_local = Decimal(rule["params"]["max_order_value"]) / (
                    self.to_base(ccy, Decimal(1), t)
                )
                spend = min(spend, limit_local - Decimal(o.filled_value))
            if o.notional is not None:
                remaining_value = Decimal(o.notional) - Decimal(o.filled_value) - paid - fee
                want = floor_qty(
                    max(min(remaining_value, spend), Decimal(0)) / price, ins.fractional
                )
            else:
                want = min(
                    Decimal(o.quantity or 0) - Decimal(o.filled_qty),
                    floor_qty(max(spend, Decimal(0)) / price, ins.fractional),
                )
        else:
            want = min(Decimal(o.quantity or 0) - Decimal(o.filled_qty), st.qty(o.instrument_id))
        qty = min(want, cap)
        # Execution-boundary policy recheck (pause, consent, expiry, model, limits) at this event.
        fill_value_base = self.to_base(ccy, cents(max(qty, Decimal(0)) * price), t)
        held_base = self.to_base(ccy, st.qty(o.instrument_id) * bar.close, t)
        _, fx_age = self.fx_rate(t)
        equity = self._equity(st, t) if o.side == "BUY" else Decimal(0)
        intent = pol.OrderIntent(
            instrument_id=o.instrument_id,
            side=o.side,
            currency=o.currency,
            quantity=max(qty, Decimal(0)),
            notional=None,
            est_price=price,
            rule_id=o.rule_id or "",
            rule_version=o.rule_version or 0,
            model_id=self._order_model(st, o),
            data_evidence=self.evidence,
            account_version=None,
            expires_at=datetime.fromisoformat(o.expires_at),
            plan_id=o.plan_id,
            decision_id=o.decision_id,
        )
        res = pol.check(
            st,
            intent,
            now=t,
            quote_age_sessions=0,
            fx_age_sessions=fx_age,
            needs_fx=ccy != st.base_currency,
            equity_base=equity or Decimal(0),
            order_value_base=self.to_base(ccy, Decimal(o.filled_value), t) + fill_value_base,
            position_value_after_base=held_base
            + (fill_value_base if o.side == "BUY" else -fill_value_base),
            stage="execution",
            limits=self.limits,
        )
        self._require_equity(res, equity)
        if not res.approved:
            self._end_order(st, o, t, key, [list(r) for r in res.reasons])
            return
        if want <= 0:
            reason = (
                pol.Reason.INSUFFICIENT_SETTLED_CASH.value if o.side == "BUY" else "NOTHING_TO_SELL"
            )
            self._end_order(st, o, t, key, [[reason, "no affordable or permitted quantity"]])
            return
        if qty <= 0:
            # No capacity at this event (e.g. zero volume): record it so the next event is used.
            self._commit(
                st,
                [
                    (
                        "NO_FILL",
                        {
                            "order_id": o.order_id,
                            "event_session": bar.session,
                            "event_observed_at": bar.observed_at.isoformat(),
                            "reason": f"participation capacity {cap} at volume {bar.volume}",
                        },
                    )
                ],
                max(t, self._last_time(st)),
                key,
            )
            return
        value = cents(qty * price)
        if o.notional is not None:
            # Done when the unspent notional, after this fill and the commission a further fill
            # would pay, cannot buy one more tradable increment at this price.
            left = Decimal(o.notional) - Decimal(o.filled_value) - paid - value - fee - fee
            done = left <= 0 or floor_qty(left / price, ins.fractional) == 0
        else:
            done = Decimal(o.quantity or 0) - Decimal(o.filled_qty) - qty <= 0
        status_after = "FILLED" if done else "PARTIAL"
        payload = {
            "order_id": o.order_id,
            "fill_id": f"{o.order_id}-f{bar.session}",
            "quantity": str(qty),
            "price": str(price),
            "value": str(value),
            "commission": str(fee),
            "reference_close": str(bar.close),
            "slippage_cost": str(cents(abs(price - bar.close) * qty)),
            "event_session": bar.session,
            "event_observed_at": bar.observed_at.isoformat(),
            "settle_date": self._settle_date(bar.session_date).isoformat(),
            "status_after": status_after,
            "source": f"SIMULATED ({self.evidence} {bar.source})",
        }
        self._commit(st, [("FILL", payload)], max(t, self._last_time(st)), key)

    def _order_model(self, st: AccountState, o: OrderRecord) -> str:
        if o.rule_id is None:
            return ""
        rule = st.rules.get(o.rule_id)
        return "" if rule is None else rule["params"].get("model_id", "")

    # -- plans (multi-leg rebalance) -----------------------------------------------------------
    def create_plan(
        self, tenant: str, account: str, plan: dict[str, Any], sell: pol.OrderIntent, at: datetime
    ) -> tuple[str | None, pol.PolicyResult]:
        st = self.catch_up(tenant, account, at)
        pinned = sell.account_version
        before = st.version
        st, _, replayed = self._commit(
            st, [("PLAN_CREATED", plan)], at, _key("plan", plan["plan_id"])
        )
        if not replayed and pinned is not None and pinned == before:
            # Decision -> plan -> first leg is one logical command: re-pin past our own PLAN_CREATED.
            sell = dataclasses.replace(sell, account_version=st.version)
        oid, res = self.submit(tenant, account, sell, at, _key("plan", plan["plan_id"], "sell"))
        st = self.state(tenant, account)
        if oid is None:
            step = {
                "plan_id": plan["plan_id"],
                "step": "sell",
                "plan_status": "FAILED",
                "reasons": res.codes(),
            }
        else:
            step = {"plan_id": plan["plan_id"], "step": "sell", "order_id": oid}
        self._commit(st, [("PLAN_STEP_DONE", step)], at, _key("plan", plan["plan_id"], "sell-done"))
        return oid, res

    def plan_status(self, st: AccountState, plan_id: str) -> str:
        p = st.plans[plan_id]
        if p["status"] != "ACTIVE":
            return str(p["status"])
        done = p["done"]
        sell = self._plan_order(st, plan_id, "SELL")
        if sell and OrderStatus(sell.status) in (OrderStatus.OPEN, OrderStatus.PARTIAL):
            return "WAITING_SELL_FILL"
        if "buy" in done:
            return "WAITING_BUY_FILL"
        if sell and any(s["order_id"] == sell.order_id for s in st.settlements):
            return "WAITING_SETTLEMENT"
        return "PAUSED_WAITING" if st.paused else "WAITING_BUY_SUBMISSION"

    def _plan_order(self, st: AccountState, plan_id: str, side: str) -> OrderRecord | None:
        os_ = [o for o in st.orders.values() if o.plan_id == plan_id and o.side == side]
        return os_[0] if os_ else None

    def _fail_plan(self, st: AccountState, pid: str, t: datetime, step: str, reason: str) -> None:
        self._commit(
            st,
            [
                (
                    "PLAN_STEP_DONE",
                    {"plan_id": pid, "step": step, "plan_status": "FAILED", "reason": reason},
                )
            ],
            max(t, self._last_time(st)),
            _key("plan", pid, step),
        )

    def _net_proceeds(self, st: AccountState, sell: OrderRecord) -> Decimal:
        fills = [e["payload"] for e in self._order_events(st, sell.order_id) if e["kind"] == "FILL"]
        return sum((Decimal(f["value"]) - Decimal(f["commission"]) for f in fills), Decimal("0.00"))

    def _advance_plans(self, tenant: str, account: str, t: datetime) -> None:
        st = self.state(tenant, account)
        for pid, p in list(st.plans.items()):
            st = self.state(tenant, account)
            if st.plans[pid]["status"] != "ACTIVE":
                continue
            sell = self._plan_order(st, pid, "SELL")
            if sell is None:
                continue
            ss = OrderStatus(sell.status)
            if ss in (OrderStatus.REJECTED, OrderStatus.EXPIRED, OrderStatus.CANCELED):
                self._fail_plan(st, pid, t, "abort", f"sell leg {ss.value}; holdings unchanged")
                continue
            if ss != OrderStatus.FILLED or any(
                s["order_id"] == sell.order_id for s in st.settlements
            ):
                continue  # wait: proceeds must be fully filled and settled before the next leg
            proceeds = self._net_proceeds(st, sell)
            if st.paused:
                # Paused: remaining legs wait (no conversion, no submission) until resumed.
                if not any(
                    e["kind"] == "PLAN_NOTE"
                    and e["payload"].get("note") == "PAUSED_WAITING"
                    and e["payload"].get("plan_id") == pid
                    for e in self.ledger.events(tenant, account)
                ):
                    self._commit(
                        st,
                        [("PLAN_NOTE", {"plan_id": pid, "note": "PAUSED_WAITING"})],
                        max(t, self._last_time(st)),
                        _key("plan", pid, "paused", t.isoformat()),
                    )
                continue
            notional = proceeds
            if "fx" not in p["done"] and p["from_currency"] != p["to_currency"]:
                rate, fx_age = self.fx_rate(t)
                if rate is None or fx_age is None or fx_age > self.limits.max_fx_age_sessions:
                    self._commit(
                        st,
                        [("PLAN_NOTE", {"plan_id": pid, "note": pol.Reason.STALE_FX.value})],
                        max(t, self._last_time(st)),
                        _key("plan", pid, "fxstale", t.isoformat()),
                    )
                    continue
                fee = self.costs.fx_fee(fx_fee_base_cad(p["from_currency"], proceeds, rate))
                to_amount = fx_leg(p["from_currency"], p["to_currency"], proceeds, rate, fee)
                drafts = [
                    (
                        "FX_CONVERTED",
                        {
                            "from_currency": p["from_currency"],
                            "from_amount": str(proceeds),
                            "to_currency": p["to_currency"],
                            "to_amount": str(to_amount),
                            "rate": str(rate),
                            "rate_quote": "CAD_PER_USD",
                            "fee": str(fee),
                            "fee_currency": "CAD",
                            "plan_id": pid,
                            "source": f"SIMULATED ({self.evidence} FX mid)",
                        },
                    ),
                    ("PLAN_STEP_DONE", {"plan_id": pid, "step": "fx"}),
                ]
                st = self._commit(st, drafts, max(t, self._last_time(st)), _key("plan", pid, "fx"))[
                    0
                ]
            fx_ev = [
                e
                for e in self.ledger.events(tenant, account)
                if e["kind"] == "FX_CONVERTED" and e["payload"].get("plan_id") == pid
            ]
            if fx_ev:
                notional = Decimal(fx_ev[0]["payload"]["to_amount"])
            if "buy" not in st.plans[pid]["done"]:
                bar, _ = self.quote(p["buy_instrument"], t)
                if bar is None:
                    self._fail_plan(
                        st,
                        pid,
                        t,
                        "abort-buy",
                        f"{pol.Reason.DATA_UNAVAILABLE.value}: no quote for {p['buy_instrument']}; "
                        "proceeds remain as cash",
                    )
                    continue
                nxt = [d for d in self.market.session_dates if close_time(d) >= t]
                expires = close_time(nxt[0]) + timedelta(minutes=1) if nxt else t
                intent = pol.OrderIntent(
                    instrument_id=p["buy_instrument"],
                    side="BUY",
                    currency=p["to_currency"],
                    quantity=None,
                    notional=notional,
                    est_price=bar.close,
                    rule_id=p["rule_id"],
                    rule_version=p["rule_version"],
                    model_id=p["model_id"],
                    data_evidence=self.evidence,
                    account_version=None,
                    expires_at=expires,
                    plan_id=pid,
                    decision_id=p["decision_id"],
                )
                tt = max(t, self._last_time(st))
                oid, res = self.submit(tenant, account, intent, tt, _key("plan", pid, "buy"))
                st = self.state(tenant, account)
                st = self._commit(
                    st,
                    [
                        (
                            "PLAN_STEP_DONE",
                            {
                                "plan_id": pid,
                                "step": "buy",
                                "order_id": oid,
                                "plan_status": None if oid else "FAILED",
                                "reasons": res.codes(),
                            },
                        )
                    ],
                    tt,
                    _key("plan", pid, "buy-done"),
                )[0]
            buy = self._plan_order(st, pid, "BUY")
            if buy is None or st.plans[pid]["status"] != "ACTIVE":
                continue
            bs = OrderStatus(buy.status)
            if bs in (OrderStatus.REJECTED, OrderStatus.EXPIRED, OrderStatus.CANCELED):
                self._fail_plan(
                    st, pid, t, "abort-buy", f"buy leg {bs.value}; proceeds remain as cash"
                )
            elif bs == OrderStatus.FILLED:
                self._commit(
                    st,
                    [
                        (
                            "PLAN_STEP_DONE",
                            {"plan_id": pid, "step": "complete", "plan_status": "COMPLETED"},
                        )
                    ],
                    max(t, self._last_time(st)),
                    _key("plan", pid, "complete"),
                )
