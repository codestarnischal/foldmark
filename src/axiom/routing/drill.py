"""Order-routing drill: scripted failure scenarios against the contract broker double.

Each scenario builds a fresh routing stack in its own directory, drives it, and checks the
outcome with explicit assertions. ``axiom routing drill`` runs them all and prints the results;
the unit tests run the same scenarios. Nothing here touches a network or a real broker. The
live-shaped scenarios use the contract double presented as a non-simulated connection so the
live gates can be exercised; they prove the gates, not any broker integration.
"""

from __future__ import annotations

import threading
import traceback
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from decimal import ROUND_HALF_EVEN, Decimal
from pathlib import Path
from typing import Any

from axiom.routing.approvals import ApprovalBook, ApprovalError
from axiom.routing.broker import (
    CAPABILITY_MATRIX,
    PAPER_CAPABILITIES,
    ContractBroker,
    Fault,
    ReadOnlyBrokerAdapter,
    ScopeError,
    SubmitRequest,
    live_shaped,
)
from axiom.routing.contracts import (
    OrderSheet,
    OrderStatus,
    OrderType,
    StepUp,
    TenantMode,
    TimeInForce,
    mode_root,
)
from axiom.routing.modes import (
    DeploymentControls,
    OperatorAuthorization,
    SubmitGate,
    TenantModeBook,
    issue_authorization,
)
from axiom.routing.orders import (
    Dispatcher,
    ExternalFacts,
    LedgerTampered,
    ModeIsolationError,
    OrderBook,
)
from axiom.routing.risk import (
    MANUAL_MODEL,
    POLICY_VERSION,
    AccountFacts,
    LiveFacts,
    MarketFacts,
    RiskJournal,
    RiskService,
)
from axiom.routing.shadow import ShadowRunner
from axiom.security.signing import LocalMLDSA65Signer

T0 = datetime(2026, 12, 7, 15, 0, tzinfo=UTC)
TENANT = "tenant-drill"
OTHER_TENANT = "tenant-other"
ACCOUNT = "acct-1"
INSTRUMENT = "ins-001"
LIVE_BROKER = "contract-double-live-shape"


class SimulatedCrash(BaseException):
    """Stands in for the process dying between the broker call and recording its result."""


class Rig:
    """A complete routing stack for one tenant in one mode, backed by files under ``root``."""

    def __init__(
        self,
        root: Path,
        mode: TenantMode = TenantMode.PRACTICE,
        *,
        deployment: DeploymentControls | None = None,
        authorization: OperatorAuthorization | None = None,
        operator_keys: tuple[str, ...] = (),
        broker: ContractBroker | None = None,
        real_data: bool | None = None,
    ) -> None:
        self.root = Path(root)
        self.mode = mode
        self.real_data = mode is not TenantMode.PRACTICE if real_data is None else real_data
        self.broker = broker or ContractBroker(
            PAPER_CAPABILITIES if mode is TenantMode.PRACTICE else live_shaped()
        )
        self.deployment = deployment or DeploymentControls()
        self.authorization = authorization
        self.operator_keys = operator_keys
        self.initial_cash = {"CAD": Decimal("50000.00"), "USD": Decimal("0.00")}
        self.initial_positions = {INSTRUMENT: Decimal("100")}
        self.price = Decimal("100.00")
        self.price_at = T0 - (timedelta(seconds=30) if self.real_data else timedelta(hours=1))
        self.snapshot_version = 1
        self.consent_version: int | None = 1
        self.orders_last_minute = 0
        self.hooks: dict[str, Callable[[OrderSheet], None]] = {}
        self.open()
        if mode is not TenantMode.PRACTICE:
            # Drill setup records the mode directly so later layers can be shown to hold on their
            # own; the risk-checked transition is exercised in `mode_change_needs_evidence`.
            self.modes.record(TENANT, mode, "drill-setup", T0 - timedelta(days=1), "drill-setup")

    def open(self) -> None:
        self.risk = RiskService(RiskJournal(self.root / "risk.sqlite"))
        self.gate = SubmitGate(self.root / "controls.sqlite")
        self.approvals = ApprovalBook(self.root / "approvals.sqlite")
        self.modes = TenantModeBook(self.root / "modes.sqlite")
        self.book = OrderBook(mode_root(self.root, self.mode) / "orders.sqlite", self.mode)
        self.dispatcher = Dispatcher(
            book=self.book,
            broker=self.broker,
            risk=self.risk,
            gate=self.gate,
            approvals=self.approvals,
            modes=self.modes,
            facts=self.facts,
            deployment=self.deployment,
            authorization=self.authorization,
            operator_keys=self.operator_keys,
            hooks=self.hooks,
        )

    def restart(self) -> None:
        """A new process: every store reopened from disk; the broker (external) keeps its state."""
        self.book.close()
        self.open()

    # -- facts the dispatcher asks for --------------------------------------------------------

    def holdings(self) -> tuple[dict[str, Decimal], dict[str, Decimal]]:
        """Cash and positions from the initial state plus every fill in the immutable ledger."""
        cash = dict(self.initial_cash)
        pos = dict(self.initial_positions)
        for v in self.book.views(TENANT):
            if v.filled_quantity:
                value = v.filled_notional.quantize(Decimal("0.01"), rounding=ROUND_HALF_EVEN)
                sign = -1 if v.sheet.side == "BUY" else 1
                cash[v.sheet.currency] = cash.get(v.sheet.currency, Decimal(0)) + sign * value
                pos[v.sheet.instrument_id] = (
                    pos.get(v.sheet.instrument_id, Decimal(0)) - sign * v.filled_quantity
                )
        return cash, pos

    def facts(self, sheet: OrderSheet, now: datetime) -> ExternalFacts:
        cash, pos = self.holdings()
        cash_res, qty_res = self.book.reserved(
            sheet.tenant, sheet.account, exclude=sheet.client_order_id
        )
        held = pos.get(sheet.instrument_id, Decimal(0))
        equity = sum(cash.values(), Decimal(0)) + sum(q * self.price for q in pos.values())
        return ExternalFacts(
            market=MarketFacts(
                instrument_id=sheet.instrument_id,
                asset_class="ETF",
                price=self.price,
                price_observed_at=self.price_at,
                price_origin="OBSERVED" if self.real_data else "SYNTHETIC",
                price_source="drill-feed" if self.real_data else "fixture",
                adv_quantity=Decimal("2000000"),
                spread_bps=Decimal("8"),
                fee_per_order=Decimal("0"),
            ),
            account=AccountFacts(
                tenant=sheet.tenant,
                account=ACCOUNT,
                base_currency="CAD",
                snapshot_version=self.snapshot_version,
                equity_base=equity,
                cash_available={c: v - cash_res.get(c, Decimal(0)) for c, v in cash.items()},
                position_quantity=held - qty_res.get(sheet.instrument_id, Decimal(0)),
                position_value_base=held * self.price,
                orders_last_minute=self.orders_last_minute,
            ),
            consent_rule_version=self.consent_version,
        )

    # -- helpers ------------------------------------------------------------------------------

    def sheet(
        self,
        *,
        side: str = "BUY",
        quantity: str = "10",
        proposal: str = "p-1",
        order_type: OrderType = OrderType.MARKET,
        limit: str | None = None,
        model: str | None = None,
        expires: datetime | None = None,
        tenant: str = TENANT,
        mode: TenantMode | None = None,
        instrument: str = INSTRUMENT,
    ) -> OrderSheet:
        mode = mode or self.mode
        model = model or (
            "rule:drift-rebalance-v1" if mode is TenantMode.PRACTICE else MANUAL_MODEL
        )
        rule = model.startswith("rule:")
        return OrderSheet(
            tenant=tenant,
            account=ACCOUNT,
            mode=mode,
            instrument_id=instrument,
            side=side,
            quantity=Decimal(quantity),
            order_type=order_type,
            limit_price=None if limit is None else Decimal(limit),
            time_in_force=TimeInForce.DAY,
            currency="CAD",
            expires_at=expires or T0 + timedelta(hours=1),
            model_id=model,
            model_version="1",
            policy_version=POLICY_VERSION,
            data_snapshot="snap-drill-1",
            account_snapshot_version=self.snapshot_version,
            proposal_id=proposal,
            reference_price=self.price,
            rule_id="rule-1" if rule else None,
            rule_version=1 if rule else None,
        )

    def approve_live(self, sheet: OrderSheet, *, step_up: bool = True, at: datetime = T0) -> None:
        su_id = None
        if step_up:
            su_id = f"su-{sheet.digest[:8]}"
            self.approvals.record_step_up(
                StepUp(su_id, TENANT, "user-1", "passkey", at - timedelta(minutes=1))
            )
        self.approvals.approve(sheet, user="user-1", now=at, step_up_id=su_id)

    def status(self, sheet: OrderSheet) -> OrderStatus:
        v = self.book.view(sheet.client_order_id, sheet.tenant)
        assert v is not None, "order not found"
        return v.status

    def submits(self) -> int:
        return sum(1 for op, _ in self.broker.calls if op == "submit")


def live_ready_rig(
    root: Path,
    *,
    auth_fields: dict[str, str] | None = None,
    auth_signer: LocalMLDSA65Signer | None = None,
    no_authorization: bool = False,
    deployment: DeploymentControls | None = None,
    broker: ContractBroker | None = None,
    real_data: bool | None = None,
) -> Rig:
    """LIVE_APPROVE with every gate satisfied against the contract double (live-shaped); each
    argument removes or changes one gate."""
    op = LocalMLDSA65Signer()
    fields = {
        "authorization_id": "opauth-drill-1",
        "operator": "drill-operator",
        "tenant": TENANT,
        "account": ACCOUNT,
        "broker": LIVE_BROKER,
        "environment": "drill",
        "max_order_notional_base": "2500",
        "issued_at": (T0 - timedelta(days=1)).isoformat(),
        "expires_at": (T0 + timedelta(days=7)).isoformat(),
    }
    auth = issue_authorization(auth_signer or op, **{**fields, **(auth_fields or {})})
    return Rig(
        root,
        TenantMode.LIVE_APPROVE,
        deployment=deployment or DeploymentControls("drill", live_order_capability=True),
        authorization=None if no_authorization else auth,
        operator_keys=(op.public_key_pem(),),
        broker=broker,
        real_data=real_data,
    )


# -- scenarios --------------------------------------------------------------------------------


def practice_happy_path(root: Path) -> str:
    r = Rig(root)
    s = r.sheet()
    assert r.dispatcher.create(s, T0).status is OrderStatus.NEW
    out = r.dispatcher.dispatch(T0)
    assert [o.result for o in out] == ["SENT"], out
    fill = r.broker.execute(s.client_order_id, Decimal("10"), Decimal("100.02"), T0)
    assert r.dispatcher.ingest([fill], T0)["applied"] == 1
    v = r.book.view(s.client_order_id, TENANT)
    assert (
        v is not None
        and v.status is OrderStatus.FILLED
        and v.average_price == Decimal("100.020000")
    )
    cash, pos = r.holdings()
    assert cash["CAD"] == Decimal("48999.80") and pos[INSTRUMENT] == Decimal("110"), (cash, pos)
    n = r.book.verify_chain()
    return f"sent once, filled 10 @ 100.02, cash 48,999.80 CAD, {n} chained events"


def idempotent_create(root: Path) -> str:
    r = Rig(root)
    s = r.sheet()
    a = r.dispatcher.create(s, T0)
    b = r.dispatcher.create(s, T0 + timedelta(seconds=1))
    assert a.client_order_id == b.client_order_id
    r.dispatcher.dispatch(T0)
    r.dispatcher.dispatch(T0 + timedelta(seconds=2))
    assert r.submits() == 1 and r.broker.accepted == 1
    return f"two creates, two dispatch passes: one order {s.client_order_id}"


def timeout_after_accept_reconciles(root: Path) -> str:
    r = Rig(root)
    s = r.sheet()
    r.dispatcher.create(s, T0)
    r.broker.inject("submit", Fault.TIMEOUT_AFTER_ACCEPT)
    assert [o.result for o in r.dispatcher.dispatch(T0)] == ["UNKNOWN"]
    assert r.status(s) is OrderStatus.UNKNOWN
    assert r.dispatcher.dispatch(T0 + timedelta(seconds=1)) == [], (
        "an UNKNOWN order must not be resent"
    )
    out = r.dispatcher.reconcile(T0 + timedelta(seconds=1))
    assert [o.result for o in out] == ["RECONCILED"], out
    assert r.status(s) is OrderStatus.OPEN and r.submits() == 1 and r.broker.accepted == 1
    return "timeout -> UNKNOWN -> lookup found it -> OPEN; no resend"


def timeout_before_accept_resends_same_id(root: Path) -> str:
    r = Rig(root)
    s = r.sheet()
    r.dispatcher.create(s, T0)
    r.broker.inject("submit", Fault.TIMEOUT_BEFORE_ACCEPT)
    r.dispatcher.dispatch(T0)
    assert r.status(s) is OrderStatus.UNKNOWN
    t = T0 + timedelta(seconds=1)
    assert [o.result for o in r.dispatcher.reconcile(t)] == ["NOT_FOUND"]
    assert r.dispatcher.reconcile(t) == [], "the second lookup waits for the spacing interval"
    t += timedelta(seconds=31)
    assert [o.result for o in r.dispatcher.reconcile(t)] == ["REQUEUED"]
    assert [o.result for o in r.dispatcher.dispatch(t)] == ["SENT"]
    ids = [c for op, c in r.broker.calls if op == "submit"]
    assert ids == [s.client_order_id, s.client_order_id] and r.broker.accepted == 1
    return "lost request: two not-found lookups 30 s apart, then one resend with the same id"


def stale_lookup_cannot_duplicate(root: Path) -> str:
    r = Rig(root)
    s = r.sheet()
    r.dispatcher.create(s, T0)
    r.broker.inject("submit", Fault.TIMEOUT_AFTER_ACCEPT)
    r.broker.inject("lookup", Fault.LOOKUP_STALE, Fault.LOOKUP_STALE)
    r.dispatcher.dispatch(T0)
    r.dispatcher.reconcile(T0)
    r.dispatcher.reconcile(T0 + timedelta(seconds=30))
    assert r.dispatcher.dispatch(T0 + timedelta(seconds=30))[0].result == "SENT"
    assert r.broker.accepted == 1 and r.status(s) is OrderStatus.OPEN
    return "lookup missed an accepted order twice; the resend hit broker de-duplication: one order"


def crash_after_send_recovers(root: Path) -> str:
    r = Rig(root)
    s = r.sheet()
    r.dispatcher.create(s, T0)

    def crash(_: OrderSheet) -> None:
        raise SimulatedCrash

    r.hooks["after_submit"] = crash
    try:
        r.dispatcher.dispatch(T0)
        raise AssertionError("the crash hook did not fire")
    except SimulatedCrash:
        pass
    assert r.broker.accepted == 1
    r.hooks.clear()
    r.restart()
    assert r.book.outbox_state(s.client_order_id) == "CLAIMED"
    out = r.dispatcher.recover(T0 + timedelta(minutes=1))
    assert [o.result for o in out] == ["RECONCILED"], out
    assert r.status(s) is OrderStatus.OPEN and r.submits() == 1
    return "crash after the broker accepted: restart -> UNKNOWN -> lookup -> OPEN; sent once"


def duplicate_webhook_applied_once(root: Path) -> str:
    r = Rig(root)
    s = r.sheet()
    r.dispatcher.create(s, T0)
    r.dispatcher.dispatch(T0)
    fill = r.broker.execute(s.client_order_id, Decimal("10"), Decimal("100"), T0)
    redelivered = replace(fill, event_id=fill.event_id + "-poll")  # same execution via polling
    counts = r.dispatcher.ingest([fill, fill, redelivered], T0)
    v = r.book.view(s.client_order_id, TENANT)
    assert v is not None and v.filled_quantity == Decimal("10"), v
    assert counts["applied"] == 1 and counts["duplicate"] == 2, counts
    return "one execution delivered three times (webhook x2, poll x1): applied once"


def cancel_fill_race(root: Path) -> str:
    r = Rig(root)
    s = r.sheet()
    r.dispatcher.create(s, T0)
    r.dispatcher.dispatch(T0)
    fill = r.broker.execute(
        s.client_order_id, Decimal("10"), Decimal("100"), T0
    )  # venue fills first
    v = r.dispatcher.cancel(s.client_order_id, TENANT, T0)  # cancel arrives too late
    assert v is not None and v.status is OrderStatus.OPEN, v
    r.dispatcher.ingest([fill], T0)
    assert r.status(s) is OrderStatus.FILLED
    return "fill beat the cancel: CANCEL_REJECTED, then the fill -> FILLED"


def late_fill_after_cancel(root: Path) -> str:
    r = Rig(root)
    s = r.sheet()
    r.dispatcher.create(s, T0)
    r.dispatcher.dispatch(T0)
    r.dispatcher.ingest([r.broker.execute(s.client_order_id, Decimal("4"), Decimal("100"), T0)], T0)
    v = r.dispatcher.cancel(s.client_order_id, TENANT, T0 + timedelta(seconds=5))
    assert v is not None and v.status is OrderStatus.CANCELED
    late = r.broker.execute(
        s.client_order_id, Decimal("2"), Decimal("100"), T0 + timedelta(seconds=4), force=True
    )
    counts = r.dispatcher.ingest([late], T0 + timedelta(seconds=6))
    v = r.book.view(s.client_order_id, TENANT)
    assert v is not None and v.status is OrderStatus.CANCELED and v.filled_quantity == Decimal("6")
    assert v.late_fill and counts["late"] == 1
    cash_res, _ = r.book.reserved(TENANT, ACCOUNT)
    assert cash_res == {}, "a canceled order reserves no cash"
    return "partial 4, cancel, late fill 2 -> CANCELED with 6 filled, flagged late"


def circuit_breaker_opens_and_recovers(root: Path) -> str:
    r = Rig(root)
    sheets = [r.sheet(proposal=f"p-{i}") for i in range(4)]
    for s in sheets:
        r.dispatcher.create(s, T0)
    r.broker.inject("submit", Fault.UNAVAILABLE, Fault.UNAVAILABLE, Fault.UNAVAILABLE)
    out = r.dispatcher.dispatch(T0)
    assert [o.result for o in out] == ["NOT_SENT", "NOT_SENT", "NOT_SENT", "DEFERRED"], out
    assert r.dispatcher.breaker.state(T0) == "OPEN"
    t = T0 + timedelta(minutes=5)
    assert r.dispatcher.breaker.state(t) == "HALF_OPEN"
    out = r.dispatcher.dispatch(t)
    assert [o.result for o in out] == ["SENT"] * 4, out
    assert r.dispatcher.breaker.state(t) == "CLOSED" and r.broker.accepted == 4
    return "3 refused connections opened the breaker; after 5 min a probe succeeded and it closed"


def orphan_fill_locks_submissions(root: Path) -> str:
    r = Rig(root)
    orphan = r.broker.foreign_fill("fm-not-ours", Decimal("5"), Decimal("100"), T0)
    assert r.dispatcher.ingest([orphan], T0)["orphan"] == 1
    s = r.sheet()
    r.dispatcher.create(s, T0)
    t = T0 + timedelta(minutes=30)  # past the 5-minute cooldown, inside the proposal hour
    assert r.dispatcher.dispatch(t)[0].result == "DEFERRED", (
        "a locked breaker does not reopen by time"
    )
    r.dispatcher.breaker.reset("operator-1", t)
    assert r.dispatcher.dispatch(t)[0].result == "SENT"
    return "a fill for an unknown order locked submissions until an operator reset"


def overfill_is_an_anomaly(root: Path) -> str:
    r = Rig(root)
    s = r.sheet()
    r.dispatcher.create(s, T0)
    r.dispatcher.dispatch(T0)
    a = r.broker.execute(s.client_order_id, Decimal("10"), Decimal("100"), T0)
    b = r.broker.foreign_fill(s.client_order_id, Decimal("1"), Decimal("100"), T0)
    counts = r.dispatcher.ingest([a, b], T0)
    v = r.book.view(s.client_order_id, TENANT)
    assert v is not None and counts["anomaly"] == 1 and "overfill" in v.anomalies[0]
    assert r.dispatcher.breaker.state(T0) == "LOCKED"
    return "an 11th share on a 10-share order: recorded, flagged, submissions locked"


def pause_at_the_submit_boundary(root: Path) -> str:
    r = Rig(root)
    s = r.sheet()
    r.dispatcher.create(s, T0)
    r.hooks["before_gate"] = lambda sh: r.gate.pause(
        TENANT, "user-1", T0
    )  # after the risk re-check
    out = r.dispatcher.dispatch(T0)
    assert [o.result for o in out] == ["VETOED"] and out[0].detail == "PAUSED", out
    assert r.submits() == 0 and r.status(s) is OrderStatus.VETOED
    return "pause landed between the risk re-check and the send: blocked at the boundary, 0 sent"


def pause_waits_for_in_flight_submit(root: Path) -> str:
    r = Rig(root)
    first = r.sheet(proposal="p-a")
    r.dispatcher.create(first, T0)
    entered, release = threading.Event(), threading.Event()

    def slow_submit(_: SubmitRequest) -> None:
        entered.set()
        release.wait(5)

    r.broker.on_submit = slow_submit
    t1 = threading.Thread(target=r.dispatcher.dispatch, args=(T0,))
    t1.start()
    assert entered.wait(5)
    receipts: list[object] = []
    t2 = threading.Thread(target=lambda: receipts.append(r.dispatcher.pause(TENANT, "user-1", T0)))
    t2.start()
    t2.join(0.3)
    assert t2.is_alive(), "pause must wait for the submission already in flight"
    release.set()
    t1.join(5)
    t2.join(5)
    r.broker.on_submit = None
    receipt = receipts[0]
    assert first.client_order_id in receipt.still_open  # type: ignore[attr-defined]
    second = r.sheet(proposal="p-b")
    v = r.dispatcher.create(second, T0 + timedelta(seconds=1))
    assert (
        v.status is OrderStatus.VETOED and ("PAUSED", "tenant paused new submissions") in v.vetoes
    )
    assert r.submits() == 1
    return "pause returned only after the in-flight send finished; that order is listed open, nothing after it sent"


def pause_withholds_queue(root: Path) -> str:
    r = Rig(root)
    a, b = r.sheet(proposal="p-a"), r.sheet(proposal="p-b")
    r.dispatcher.create(a, T0)
    r.dispatcher.dispatch(T0)
    r.dispatcher.create(b, T0)
    receipt = r.dispatcher.pause(TENANT, "user-1", T0)
    assert receipt.withheld == (b.client_order_id,) and receipt.still_open == (a.client_order_id,)
    assert r.dispatcher.dispatch(T0) == [] and r.submits() == 1
    r.gate.resume(TENANT, "user-1", T0 + timedelta(minutes=1))
    assert r.status(b) is OrderStatus.VETOED, "resume does not revive a withheld order"
    return "pause withheld 1 queued order and listed 1 open order; resume revived nothing"


def kill_switch_blocks_all(root: Path) -> str:
    r = Rig(root)
    s = r.sheet()
    r.dispatcher.create(s, T0)
    r.gate.kill("operator-1", T0, "incident drill")
    out = r.dispatcher.dispatch(T0)
    assert out[0].result == "VETOED" and "KILL_SWITCH" in out[0].detail and r.submits() == 0
    return "global kill switch vetoed the queued order at dispatch"


def stale_data_vetoed_at_dispatch(root: Path) -> str:
    r = Rig(root)
    s = r.sheet(expires=T0 + timedelta(days=10))
    assert r.dispatcher.create(s, T0).status is OrderStatus.NEW
    t = r.price_at + timedelta(days=5)  # no new close for five days
    out = r.dispatcher.dispatch(t)
    assert out[0].result == "VETOED" and "DATA_STALE" in out[0].detail and r.submits() == 0, out
    return "fresh at creation, stale at dispatch: vetoed DATA_STALE, nothing sent"


def reserves_count_against_cash(root: Path) -> str:
    r = Rig(root)
    r.initial_cash["CAD"] = Decimal("2000.00")
    a = r.sheet(proposal="p-a", quantity="10", instrument="ins-002")  # 1,010 with the buffer
    b = r.sheet(proposal="p-b", quantity="10", instrument="ins-002")
    assert r.dispatcher.create(a, T0).status is OrderStatus.NEW
    v = r.dispatcher.create(b, T0)
    assert v.status is OrderStatus.VETOED and any(c == "INSUFFICIENT_CASH" for c, _ in v.vetoes), (
        v.vetoes
    )
    return "the first queued buy reserved its cash; the second was vetoed INSUFFICIENT_CASH"


def snapshot_change_requires_new_proposal(root: Path) -> str:
    r = Rig(root)
    s = r.sheet()
    r.dispatcher.create(s, T0)
    r.snapshot_version = 2  # a deposit or an outside trade changed the account
    out = r.dispatcher.dispatch(T0)
    assert "SNAPSHOT_CHANGED" in out[0].detail and r.submits() == 0
    return "the account changed after the proposal: vetoed SNAPSHOT_CHANGED"


def live_off_by_default(root: Path) -> str:
    # Every other live layer satisfied; only the deployment capability is at its default.
    r = live_ready_rig(root, deployment=DeploymentControls("drill"))
    s = r.sheet()
    r.approve_live(s)
    v = r.dispatcher.create(s, T0)
    assert v.status is OrderStatus.VETOED and [c for c, _ in v.vetoes] == ["LIVE_CAPABILITY_OFF"], (
        v.vetoes
    )
    assert r.submits() == 0
    env = DeploymentControls.from_env({})
    assert not env.live_order_capability
    for value in ("true", "1", "yes", "on", "ENABLED", "enabled "):
        assert not DeploymentControls.from_env(
            {"FOLDMARK_LIVE_ORDER_CAPABILITY": value}
        ).live_order_capability
    return "with no deployment capability (the default) a fully approved live order is vetoed"


def live_gates_each_veto(root: Path) -> str:
    """All gates satisfied sends one order; removing any single gate vetoes it."""
    r = live_ready_rig(root / "all")
    s = r.sheet()
    r.approve_live(s)
    assert r.dispatcher.create(s, T0).status is OrderStatus.NEW
    assert r.dispatcher.dispatch(T0)[0].result == "SENT"

    other_key = LocalMLDSA65Signer()

    def base(**kw: Any) -> Callable[[Path], tuple[Rig, OrderSheet]]:
        def make(p: Path) -> tuple[Rig, OrderSheet]:
            rig = live_ready_rig(p, **kw)
            sh = rig.sheet()
            rig.approve_live(sh)
            return rig, sh

        return make

    def no_approval(p: Path) -> tuple[Rig, OrderSheet]:
        rig = live_ready_rig(p)
        return rig, rig.sheet()

    def changed_after_approval(p: Path) -> tuple[Rig, OrderSheet]:
        rig = live_ready_rig(p)
        approved = rig.sheet(quantity="10")
        rig.approve_live(approved)
        return rig, rig.sheet(quantity="12")  # quantity changed after approval

    def no_step_up(p: Path) -> tuple[Rig, OrderSheet]:
        rig = live_ready_rig(p)
        sh = rig.sheet()
        rig.approve_live(sh, step_up=False)
        return rig, sh

    def rule_model(p: Path) -> tuple[Rig, OrderSheet]:
        rig = live_ready_rig(p)
        sh = rig.sheet(model="rule:drift-rebalance-v1")
        rig.approve_live(sh)
        return rig, sh

    def above_operator_cap(p: Path) -> tuple[Rig, OrderSheet]:
        rig = live_ready_rig(p)
        sh = rig.sheet(quantity="30")  # ~3,030 CAD > the 2,500 authorized
        rig.approve_live(sh)
        return rig, sh

    def read_only(p: Path) -> tuple[Rig, OrderSheet]:
        caps = replace(CAPABILITY_MATRIX["snaptrade:questrade"], broker=LIVE_BROKER)
        rig = live_ready_rig(p, broker=ContractBroker(caps))
        sh = rig.sheet()
        rig.approve_live(sh)
        return rig, sh

    def paper_broker(p: Path) -> tuple[Rig, OrderSheet]:
        rig = live_ready_rig(
            p, broker=ContractBroker(replace(PAPER_CAPABILITIES, broker=LIVE_BROKER))
        )
        sh = rig.sheet()
        rig.approve_live(sh)
        return rig, sh

    def synthetic_data(p: Path) -> tuple[Rig, OrderSheet]:
        rig = live_ready_rig(p, real_data=False)
        sh = rig.sheet()
        rig.approve_live(sh)
        return rig, sh

    def tenant_not_live(p: Path) -> tuple[Rig, OrderSheet]:
        rig = live_ready_rig(p)
        rig.modes.record(
            TENANT, TenantMode.PRACTICE, "user-1", T0 - timedelta(hours=1), "downgrade"
        )
        sh = rig.sheet()
        rig.approve_live(sh)
        return rig, sh

    cases: list[tuple[str, Callable[[Path], tuple[Rig, OrderSheet]], str]] = [
        (
            "no deployment capability",
            base(deployment=DeploymentControls("drill")),
            "LIVE_CAPABILITY_OFF",
        ),
        ("no operator authorization", base(no_authorization=True), "OPERATOR_AUTHORIZATION"),
        (
            "authorization signed by an unpinned key",
            base(auth_signer=other_key),
            "OPERATOR_AUTHORIZATION",
        ),
        (
            "authorization expired",
            base(auth_fields={"expires_at": (T0 - timedelta(minutes=1)).isoformat()}),
            "OPERATOR_AUTHORIZATION",
        ),
        (
            "authorization for another account",
            base(auth_fields={"account": "acct-9"}),
            "OPERATOR_AUTHORIZATION",
        ),
        (
            "authorization for another environment",
            base(auth_fields={"environment": "production"}),
            "OPERATOR_AUTHORIZATION",
        ),
        ("order above the operator cap", above_operator_cap, "OPERATOR_AUTHORIZATION"),
        ("tenant not in LIVE_APPROVE", tenant_not_live, "MODE_MISMATCH"),
        ("read-only connection", read_only, "BROKER_CAPABILITY"),
        ("simulated broker", paper_broker, "BROKER_SIMULATED"),
        ("no approval", no_approval, "APPROVAL_MISSING"),
        ("order changed after approval", changed_after_approval, "APPROVAL_MISSING"),
        ("approval without step-up", no_step_up, "STEP_UP_REQUIRED"),
        ("synthetic data", synthetic_data, "DATA_NOT_REAL"),
        ("model not promoted for live", rule_model, "MODEL_NOT_ALLOWED"),
    ]
    lines = []
    for i, (label, make, code) in enumerate(cases):
        rig, sh = make(root / f"case-{i:02d}")
        v = rig.dispatcher.create(sh, T0)
        codes = {c for c, _ in v.vetoes}
        assert v.status is OrderStatus.VETOED and code in codes, (label, v.vetoes)
        assert rig.dispatcher.dispatch(T0) == [] and rig.submits() == 0, label
        lines.append(f"{label}: {code}")
    return f"all gates -> sent; each of {len(cases)} single removals -> vetoed, 0 sent"


def approval_bound_to_digest(root: Path) -> str:
    r = live_ready_rig(root)
    s = r.sheet(quantity="10")
    r.approve_live(s)
    changed = r.sheet(quantity="12")
    assert changed.digest != s.digest
    assert r.approvals.current(changed.digest, TENANT) is None
    # An approval presented for the wrong sheet is a mismatch, not a pass.
    facts = r.dispatcher.risk_facts(changed, T0)
    appr = r.approvals.current(s.digest, TENANT)
    forged = replace(facts, authority=replace(facts.authority, approval=appr))
    d = r.risk.check(changed, forged, stage="create", now=T0)
    assert "APPROVAL_MISMATCH" in d.codes
    r.approvals.revoke(s.digest, user="user-1", now=T0 + timedelta(seconds=1))
    assert r.approvals.current(s.digest, TENANT) is None
    return "changing quantity changed the digest; the old approval matched nothing and could be revoked"


def mode_change_needs_evidence(root: Path) -> str:
    r = Rig(root)
    caps = live_shaped()
    d = r.risk.check_mode_change(
        tenant=TENANT,
        account=ACCOUNT,
        current=TenantMode.PRACTICE,
        target=TenantMode.LIVE_APPROVE,
        now=T0,
        read_connection_verified=False,
        live=LiveFacts(broker=caps),
    )
    assert set(d.codes) == {
        "READ_CONNECTION_UNVERIFIED",
        "LIVE_CAPABILITY_OFF",
        "OPERATOR_AUTHORIZATION",
    }, d.codes
    down = r.risk.check_mode_change(
        tenant=TENANT,
        account=ACCOUNT,
        current=TenantMode.LIVE_APPROVE,
        target=TenantMode.PRACTICE,
        now=T0,
        read_connection_verified=False,
        live=LiveFacts(broker=caps),
    )
    assert down.allowed
    return (
        "PRACTICE -> LIVE_APPROVE refused for 3 reasons; moving back to PRACTICE is always allowed"
    )


def shadow_sends_nothing(root: Path) -> str:
    r = Rig(
        root,
        TenantMode.LIVE_SHADOW,
        broker=ContractBroker(CAPABILITY_MATRIX["snaptrade:questrade"]),
    )
    s = r.sheet(model="rule:drift-rebalance-v1")
    v = r.dispatcher.create(s, T0)
    assert v.status is OrderStatus.VETOED and {c for c, _ in v.vetoes} >= {"MODE_SHADOW_ONLY"}
    shadow = ShadowRunner(root / "shadow.sqlite", r.risk)
    rec = shadow.evaluate(s, r.dispatcher.risk_facts(s, T0), T0)
    assert rec.would_send, rec.decision.codes
    assert r.broker.calls == [], "the broker saw a call in shadow mode"
    try:
        r.approvals.approve(s, user="user-1", now=T0)
        raise AssertionError("a shadow sheet was approvable")
    except ApprovalError:
        pass
    return "shadow recorded a would-send order; the broker saw 0 calls; nothing was approvable"


def observe_places_nothing(root: Path) -> str:
    r = Rig(
        root,
        TenantMode.LIVE_OBSERVE,
        broker=ContractBroker(CAPABILITY_MATRIX["snaptrade:questrade"]),
    )
    s = r.sheet()
    v = r.dispatcher.create(s, T0)
    assert v.status is OrderStatus.VETOED and "MODE_READ_ONLY" in {c for c, _ in v.vetoes}
    assert r.broker.calls == []
    return "LIVE_OBSERVE vetoed the order MODE_READ_ONLY; 0 broker calls"


def read_only_adapter_has_no_submit_path(root: Path) -> str:
    ro = ReadOnlyBrokerAdapter(CAPABILITY_MATRIX["snaptrade:questrade"])
    r = Rig(root)
    req = SubmitRequest.from_sheet(r.sheet())
    for op in (lambda: ro.submit(req), lambda: ro.cancel(req.client_order_id, T0)):
        try:
            op()
            raise AssertionError("a read-only adapter accepted a trade operation")
        except ScopeError:
            pass
    try:
        ReadOnlyBrokerAdapter(PAPER_CAPABILITIES)
        raise AssertionError("a trade capability was accepted by the read-only adapter")
    except ValueError:
        pass
    return "submit and cancel raise ScopeError; the class refuses TRADE capabilities"


def mode_and_tenant_isolation(root: Path) -> str:
    r = Rig(root)
    live_sheet = r.sheet(mode=TenantMode.LIVE_APPROVE)
    try:
        r.book.register(
            live_sheet,
            r.risk.check(
                live_sheet, r.dispatcher.risk_facts(live_sheet, T0), stage="create", now=T0
            ),
            T0,
        )
        raise AssertionError("the Practice book accepted a live sheet")
    except ModeIsolationError:
        pass
    try:
        OrderBook(r.book.path, TenantMode.LIVE_APPROVE)
        raise AssertionError("the Practice database opened as a live order book")
    except ModeIsolationError:
        pass
    assert mode_root(root, TenantMode.PRACTICE) != mode_root(root, TenantMode.LIVE_APPROVE)
    s = r.sheet()
    r.dispatcher.create(s, T0)
    assert r.book.view(s.client_order_id, OTHER_TENANT) is None
    assert r.dispatcher.cancel(s.client_order_id, OTHER_TENANT, T0) is None
    assert r.status(s) is OrderStatus.NEW and r.book.views(OTHER_TENANT) == []
    return "a Practice book refuses live sheets and live mode; another tenant cannot see or cancel"


def ledger_tamper_detected(root: Path) -> str:
    r = Rig(root)
    s = r.sheet()
    r.dispatcher.create(s, T0)
    r.dispatcher.dispatch(T0)
    try:
        r.book.conn.execute("UPDATE order_events SET payload='{}' WHERE seq=1")
        raise AssertionError("the database allowed an update")
    except Exception as e:  # sqlite3.IntegrityError from the trigger
        assert "append-only" in str(e), e
    r.book.conn.execute("DROP TRIGGER order_events_no_update")  # an attacker with file access
    r.book.conn.execute('UPDATE order_events SET payload=\'{"decision_id":"x"}\' WHERE seq=1')
    try:
        r.book.verify_chain()
        raise AssertionError("tampering went unnoticed")
    except LedgerTampered:
        pass
    return "UPDATE refused by trigger; with the trigger dropped, the hash chain caught the edit"


def restart_reproduces_state(root: Path) -> str:
    r = Rig(root)
    a, b = r.sheet(proposal="p-a"), r.sheet(proposal="p-b", side="SELL", quantity="5")
    for s in (a, b):
        r.dispatcher.create(s, T0)
    r.dispatcher.dispatch(T0)
    r.dispatcher.ingest(
        [r.broker.execute(a.client_order_id, Decimal("10"), Decimal("100.05"), T0)], T0
    )
    r.dispatcher.ingest(
        [r.broker.execute(b.client_order_id, Decimal("3"), Decimal("99.95"), T0)], T0
    )
    before = [
        (v.client_order_id, v.status, v.filled_quantity, v.average_price)
        for v in r.book.views(TENANT)
    ]
    holdings = r.holdings()
    r.restart()
    after = [
        (v.client_order_id, v.status, v.filled_quantity, v.average_price)
        for v in r.book.views(TENANT)
    ]
    assert before == after and r.holdings() == holdings
    assert r.dispatcher.recover(T0) == [] and r.dispatcher.dispatch(T0) == []
    cash, pos = holdings
    return f"after restart: same orders, cash {cash['CAD']} CAD, {pos[INSTRUMENT]} units; nothing resent"


@dataclass(frozen=True)
class Scenario:
    name: str
    run: Callable[[Path], str]


SCENARIOS: tuple[Scenario, ...] = tuple(
    Scenario(f.__name__, f)
    for f in (
        practice_happy_path,
        idempotent_create,
        timeout_after_accept_reconciles,
        timeout_before_accept_resends_same_id,
        stale_lookup_cannot_duplicate,
        crash_after_send_recovers,
        duplicate_webhook_applied_once,
        cancel_fill_race,
        late_fill_after_cancel,
        circuit_breaker_opens_and_recovers,
        orphan_fill_locks_submissions,
        overfill_is_an_anomaly,
        pause_at_the_submit_boundary,
        pause_waits_for_in_flight_submit,
        pause_withholds_queue,
        kill_switch_blocks_all,
        stale_data_vetoed_at_dispatch,
        reserves_count_against_cash,
        snapshot_change_requires_new_proposal,
        live_off_by_default,
        live_gates_each_veto,
        approval_bound_to_digest,
        mode_change_needs_evidence,
        shadow_sends_nothing,
        observe_places_nothing,
        read_only_adapter_has_no_submit_path,
        mode_and_tenant_isolation,
        ledger_tamper_detected,
        restart_reproduces_state,
    )
)


@dataclass(frozen=True)
class DrillResult:
    name: str
    passed: bool
    detail: str


def run_drill(root: Path) -> list[DrillResult]:
    results = []
    for sc in SCENARIOS:
        d = Path(root) / sc.name
        d.mkdir(parents=True, exist_ok=False)
        try:
            results.append(DrillResult(sc.name, True, sc.run(d)))
        except AssertionError as e:
            results.append(DrillResult(sc.name, False, f"assertion failed: {e!r}"))
        except Exception as e:
            results.append(
                DrillResult(sc.name, False, "".join(traceback.format_exception_only(e)).strip())
            )
    return results
