"""The independent, deterministic risk service.

It sees an order sheet and facts gathered separately from the proposal (prices with their
timestamps and origin, account state, controls, approvals, deployment gates), and returns a
decision listing *every* reason it vetoes, not only the first. The same inputs always produce
the same decision id and reasons. Every decision is written to an append-only journal before
the caller can act on it. This module does not import the proposal, forecasting or chat code.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field, fields, is_dataclass
from datetime import datetime, timedelta
from decimal import Decimal
from enum import StrEnum
from pathlib import Path
from typing import Any

from axiom.routing._db import append_only, connect, tx
from axiom.routing.contracts import (
    Approval,
    BrokerCapabilities,
    OrderSheet,
    OrderType,
    StepUp,
    TenantMode,
)
from axiom.routing.modes import DeploymentControls, OperatorAuthorization, verify_authorization
from axiom.security.signing import canonical_json

POLICY_VERSION = "routing-risk-v1"
REAL_ORIGINS = frozenset({"OBSERVED", "BROKER"})
STEP_UP_WINDOW = timedelta(minutes=5)


class Veto(StrEnum):
    MODE_MISMATCH = "MODE_MISMATCH"
    MODE_READ_ONLY = "MODE_READ_ONLY"
    MODE_SHADOW_ONLY = "MODE_SHADOW_ONLY"
    TENANT_ACCOUNT_MISMATCH = "TENANT_ACCOUNT_MISMATCH"
    POLICY_VERSION = "POLICY_VERSION"
    MODEL_NOT_ALLOWED = "MODEL_NOT_ALLOWED"
    PROPOSAL_EXPIRED = "PROPOSAL_EXPIRED"
    SNAPSHOT_CHANGED = "SNAPSHOT_CHANGED"
    DATA_MISSING = "DATA_MISSING"
    DATA_STALE = "DATA_STALE"
    DATA_NOT_REAL = "DATA_NOT_REAL"
    PRICE_MOVED = "PRICE_MOVED"
    LIMIT_PRICE_BAND = "LIMIT_PRICE_BAND"
    FX_MISSING = "FX_MISSING"
    FX_STALE = "FX_STALE"
    CONSENT_MISSING = "CONSENT_MISSING"
    APPROVAL_MISSING = "APPROVAL_MISSING"
    APPROVAL_MISMATCH = "APPROVAL_MISMATCH"
    APPROVAL_EXPIRED = "APPROVAL_EXPIRED"
    APPROVAL_CHANNEL = "APPROVAL_CHANNEL"
    STEP_UP_REQUIRED = "STEP_UP_REQUIRED"
    PAUSED = "PAUSED"
    KILL_SWITCH = "KILL_SWITCH"
    CIRCUIT_OPEN = "CIRCUIT_OPEN"
    EQUITY_UNKNOWN = "EQUITY_UNKNOWN"
    INSUFFICIENT_CASH = "INSUFFICIENT_CASH"
    INSUFFICIENT_POSITION = "INSUFFICIENT_POSITION"
    ORDER_NOTIONAL = "ORDER_NOTIONAL"
    POSITION_WEIGHT = "POSITION_WEIGHT"
    CURRENCY_EXPOSURE = "CURRENCY_EXPOSURE"
    TURNOVER = "TURNOVER"
    ORDER_RATE = "ORDER_RATE"
    PARTICIPATION = "PARTICIPATION"
    PARTICIPATION_UNKNOWN = "PARTICIPATION_UNKNOWN"
    COST = "COST"
    COST_UNKNOWN = "COST_UNKNOWN"
    BROKER_CAPABILITY = "BROKER_CAPABILITY"
    BROKER_NOT_PAPER = "BROKER_NOT_PAPER"
    BROKER_SIMULATED = "BROKER_SIMULATED"
    LIVE_CAPABILITY_OFF = "LIVE_CAPABILITY_OFF"
    OPERATOR_AUTHORIZATION = "OPERATOR_AUTHORIZATION"
    READ_CONNECTION_UNVERIFIED = "READ_CONNECTION_UNVERIFIED"


# Models whose orders a mode may carry. No model is promoted for live: the first live workflow,
# if ever authorized, is manual order entry with per-order approval.
MANUAL_MODEL = "manual:user-entered-v1"
MODEL_ALLOWLIST: dict[tuple[TenantMode, bool], frozenset[str]] = {
    # (mode, data is real) -> models
    (TenantMode.PRACTICE, False): frozenset(
        {"rule:drift-rebalance-v1", "fixture-momentum-v1", MANUAL_MODEL}
    ),
    (TenantMode.PRACTICE, True): frozenset({"rule:drift-rebalance-v1", MANUAL_MODEL}),
    (TenantMode.LIVE_SHADOW, True): frozenset({"rule:drift-rebalance-v1", MANUAL_MODEL}),
    (TenantMode.LIVE_APPROVE, True): frozenset({MANUAL_MODEL}),
}


@dataclass(frozen=True)
class RiskLimits:
    max_order_notional_base: Decimal = Decimal("5000")
    max_position_weight: Decimal = Decimal("0.25")
    max_currency_exposure: Decimal = Decimal("0.60")  # share of equity in one non-base currency
    max_daily_turnover: Decimal = Decimal("0.50")  # traded value / equity, per day
    max_orders_per_minute: int = 5
    max_participation: Decimal = Decimal("0.01")  # order quantity / average daily volume
    max_cost_bps: Decimal = Decimal("50")
    price_band: Decimal = Decimal("0.05")  # max move from the proposal's reference price
    market_buffer: Decimal = Decimal("0.01")  # cash reserved above a market buy's reference
    max_quote_age: timedelta = timedelta(minutes=2)
    max_fx_age: timedelta = timedelta(days=4)

    @classmethod
    def for_mode(cls, mode: TenantMode) -> RiskLimits:
        if mode is TenantMode.PRACTICE:
            # Practice runs on end-of-day closes: a close is current until the next session's
            # close is due (a weekend plus a holiday is four calendar days).
            return cls(max_quote_age=timedelta(days=4))
        return cls()


@dataclass(frozen=True)
class MarketFacts:
    instrument_id: str
    asset_class: str
    price: Decimal | None
    price_observed_at: datetime | None
    price_origin: str | None  # dataplane Origin value
    price_source: str | None
    adv_quantity: Decimal | None = None
    spread_bps: Decimal | None = None
    fee_per_order: Decimal = Decimal("0")
    fx_to_base: Decimal | None = None  # base units per one unit of the order currency
    fx_observed_at: datetime | None = None


@dataclass(frozen=True)
class AccountFacts:
    tenant: str
    account: str
    base_currency: str
    snapshot_version: int
    equity_base: Decimal
    cash_available: dict[str, Decimal]  # settled cash less open-order reserves, by currency
    position_quantity: Decimal  # unreserved quantity held in this instrument
    position_value_base: Decimal
    currency_exposure_base: dict[str, Decimal] = field(default_factory=dict)
    turnover_today_base: Decimal = Decimal("0")
    orders_last_minute: int = 0


@dataclass(frozen=True)
class ControlFacts:
    paused: bool = False
    kill_switch: bool = False
    circuit_open: bool = False


@dataclass(frozen=True)
class AuthorityFacts:
    consent_rule_version: int | None = None  # active standing Practice consent for sheet.rule_id
    consent_expires_at: datetime | None = None
    approval: Approval | None = None
    step_up: StepUp | None = None


@dataclass(frozen=True)
class LiveFacts:
    broker: BrokerCapabilities
    deployment: DeploymentControls = field(default_factory=DeploymentControls)
    authorization: OperatorAuthorization | None = None
    operator_keys: tuple[str, ...] = ()


@dataclass(frozen=True)
class RiskFacts:
    mode: TenantMode  # the tenant's current mode (not the one the sheet claims)
    market: MarketFacts
    account: AccountFacts
    controls: ControlFacts
    authority: AuthorityFacts
    live: LiveFacts


@dataclass(frozen=True)
class Finding:
    code: Veto
    detail: str


@dataclass(frozen=True)
class RiskDecision:
    decision_id: str
    subject: str  # sheet digest, or "mode:<tenant>:<target>"
    stage: str
    allowed: bool
    vetoes: tuple[Finding, ...]
    measures: dict[str, str]
    evaluated_at: datetime
    policy_version: str
    facts_digest: str

    @property
    def codes(self) -> tuple[str, ...]:
        return tuple(f.code.value for f in self.vetoes)


def _plain(v: Any) -> Any:
    if is_dataclass(v) and not isinstance(v, type):
        return {f.name: _plain(getattr(v, f.name)) for f in fields(v)}
    if isinstance(v, dict):
        return {str(k): _plain(x) for k, x in v.items()}
    if isinstance(v, (list, tuple, frozenset, set)):
        items = [_plain(x) for x in v]
        return sorted(items, key=json.dumps) if isinstance(v, (set, frozenset)) else items
    if isinstance(v, Decimal):
        return str(v)
    if isinstance(v, datetime):
        return v.isoformat()
    if isinstance(v, timedelta):
        return v.total_seconds().__repr__()
    if isinstance(v, StrEnum):
        return v.value
    return v


def facts_digest(facts: Any) -> str:
    return hashlib.sha256(canonical_json(_plain(facts))).hexdigest()


_JOURNAL_DDL = """
CREATE TABLE IF NOT EXISTS risk_decisions (
  seq INTEGER PRIMARY KEY AUTOINCREMENT,
  decision_id TEXT NOT NULL,
  subject TEXT NOT NULL,
  stage TEXT NOT NULL,
  allowed INTEGER NOT NULL,
  vetoes TEXT NOT NULL,
  measures TEXT NOT NULL,
  evaluated_at TEXT NOT NULL,
  policy_version TEXT NOT NULL,
  facts_digest TEXT NOT NULL,
  facts TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS risk_decisions_subject ON risk_decisions(subject, seq);
"""


class RiskJournal:
    def __init__(self, path: Path) -> None:
        self.conn = connect(path)
        self.conn.executescript(_JOURNAL_DDL)
        append_only(self.conn, "risk_decisions")

    def record(self, d: RiskDecision, facts: Any) -> None:
        with tx(self.conn):
            self.conn.execute(
                "INSERT INTO risk_decisions (decision_id, subject, stage, allowed, vetoes, measures,"
                " evaluated_at, policy_version, facts_digest, facts) VALUES (?,?,?,?,?,?,?,?,?,?)",
                (
                    d.decision_id,
                    d.subject,
                    d.stage,
                    int(d.allowed),
                    canonical_json([[f.code.value, f.detail] for f in d.vetoes]).decode(),
                    canonical_json(d.measures).decode(),
                    d.evaluated_at.isoformat(),
                    d.policy_version,
                    d.facts_digest,
                    canonical_json(_plain(facts)).decode(),
                ),
            )

    def for_subject(self, subject: str) -> list[dict[str, Any]]:
        cur = self.conn.execute(
            "SELECT decision_id, stage, allowed, vetoes, evaluated_at FROM risk_decisions"
            " WHERE subject=? ORDER BY seq",
            (subject,),
        )
        return [
            {
                "decision_id": r[0],
                "stage": r[1],
                "allowed": bool(r[2]),
                "vetoes": json.loads(r[3]),
                "evaluated_at": r[4],
            }
            for r in cur
        ]

    def count(self) -> int:
        return int(self.conn.execute("SELECT COUNT(*) FROM risk_decisions").fetchone()[0])


STAGES = ("create", "dispatch", "shadow")


class RiskService:
    def __init__(self, journal: RiskJournal, limits: dict[TenantMode, RiskLimits] | None = None):
        self.journal = journal
        self.limits = limits or {m: RiskLimits.for_mode(m) for m in TenantMode}
        self.policy_version = POLICY_VERSION

    # -- orders ---------------------------------------------------------------------------------

    def check(
        self, sheet: OrderSheet, facts: RiskFacts, *, stage: str, now: datetime
    ) -> RiskDecision:
        if stage not in STAGES:
            raise ValueError(f"stage {stage}")
        out: list[Finding] = []
        measures: dict[str, str] = {}

        def veto(code: Veto, detail: str) -> None:
            out.append(Finding(code, detail))

        lim = self.limits[facts.mode]
        mode = facts.mode
        mkt, acct, ctl, auth, live = (
            facts.market,
            facts.account,
            facts.controls,
            facts.authority,
            facts.live,
        )

        # Mode: the sheet must have been made for the tenant's current mode, and the mode must
        # permit this stage.
        if sheet.mode is not mode:
            veto(Veto.MODE_MISMATCH, f"sheet is for {sheet.mode}, tenant is in {mode}")
        if mode is TenantMode.LIVE_OBSERVE:
            veto(Veto.MODE_READ_ONLY, "LIVE_OBSERVE reads accounts and data; it places no orders")
        if mode is TenantMode.LIVE_SHADOW and stage != "shadow":
            veto(Veto.MODE_SHADOW_ONLY, "LIVE_SHADOW records intended orders; it never sends one")
        if stage == "shadow" and mode is not TenantMode.LIVE_SHADOW:
            veto(Veto.MODE_MISMATCH, "shadow evaluation is only for LIVE_SHADOW tenants")

        if (acct.tenant, acct.account) != (sheet.tenant, sheet.account):
            veto(Veto.TENANT_ACCOUNT_MISMATCH, "account facts are for a different tenant/account")
        if mkt.instrument_id != sheet.instrument_id:
            veto(Veto.DATA_MISSING, "market facts are for a different instrument")
        if sheet.policy_version != self.policy_version:
            veto(
                Veto.POLICY_VERSION, f"sheet policy {sheet.policy_version} != {self.policy_version}"
            )
        if sheet.expires_at <= now:
            veto(Veto.PROPOSAL_EXPIRED, f"proposal expired at {sheet.expires_at.isoformat()}")
        if sheet.account_snapshot_version != acct.snapshot_version:
            veto(
                Veto.SNAPSHOT_CHANGED,
                f"proposal saw account version {sheet.account_snapshot_version}, now {acct.snapshot_version}",
            )

        # Data: a timestamped price, fresh enough, of an origin this mode accepts.
        real = mkt.price_origin in REAL_ORIGINS
        live_mode = mode in (TenantMode.LIVE_SHADOW, TenantMode.LIVE_APPROVE)
        price = mkt.price
        if price is None or mkt.price_observed_at is None or price <= 0:
            veto(Veto.DATA_MISSING, "no timestamped price")
            price = None
        else:
            age = now - mkt.price_observed_at
            measures["quote_age_s"] = str(int(age.total_seconds()))
            if age > lim.max_quote_age or age < timedelta(0):
                veto(Veto.DATA_STALE, f"price observed {mkt.price_observed_at.isoformat()}")
        if live_mode and not real:
            veto(Veto.DATA_NOT_REAL, f"price origin {mkt.price_origin} is not an observation")
        allowed_models = MODEL_ALLOWLIST.get((mode, real), frozenset())
        if sheet.model_id not in allowed_models:
            veto(Veto.MODEL_NOT_ALLOWED, f"{sheet.model_id} is not allowed in {mode} on this data")

        if price is not None:
            moved = abs(price - sheet.reference_price) / sheet.reference_price
            measures["price_move"] = f"{moved:.6f}"
            if moved > lim.price_band:
                veto(Veto.PRICE_MOVED, f"price moved {moved:.2%} since the proposal")
            if sheet.order_type is OrderType.LIMIT and sheet.limit_price is not None:
                band = abs(sheet.limit_price - price) / price
                if band > lim.price_band:
                    veto(Veto.LIMIT_PRICE_BAND, f"limit is {band:.2%} from the current price")

        # FX into the account's base currency.
        fx: Decimal | None = Decimal(1)
        if sheet.currency != acct.base_currency:
            fx = mkt.fx_to_base
            if fx is None or mkt.fx_observed_at is None:
                veto(Veto.FX_MISSING, f"no {sheet.currency}->{acct.base_currency} rate")
                fx = None
            elif now - mkt.fx_observed_at > lim.max_fx_age:
                veto(Veto.FX_STALE, f"fx observed {mkt.fx_observed_at.isoformat()}")

        # Money: cash, holdings, concentration, currency, turnover, rate, participation, cost.
        if price is not None and fx is not None:
            if sheet.order_type is OrderType.LIMIT and sheet.limit_price is not None:
                px = sheet.limit_price
            elif sheet.side == "BUY":
                px = price * (1 + lim.market_buffer)
            else:
                px = price
            gross = sheet.quantity * px
            value_base = gross * fx
            measures["order_value_base"] = f"{value_base:.2f}"
            if value_base > lim.max_order_notional_base:
                veto(Veto.ORDER_NOTIONAL, f"{value_base:.2f} > {lim.max_order_notional_base}")
            if acct.equity_base <= 0:
                veto(Veto.EQUITY_UNKNOWN, "account equity is not positive")
            else:
                eq = acct.equity_base
                if sheet.side == "BUY":
                    cash = acct.cash_available.get(sheet.currency, Decimal(0))
                    need = gross + mkt.fee_per_order
                    measures["cash_needed"] = f"{need:.2f}"
                    if need > cash:
                        veto(
                            Veto.INSUFFICIENT_CASH, f"needs {need:.2f} {sheet.currency}, has {cash}"
                        )
                    w = (acct.position_value_base + value_base) / eq
                    measures["weight_after"] = f"{w:.6f}"
                    if w > lim.max_position_weight:
                        veto(Veto.POSITION_WEIGHT, f"position would be {w:.2%} of equity")
                    if sheet.currency != acct.base_currency:
                        ex = (
                            acct.currency_exposure_base.get(sheet.currency, Decimal(0)) + value_base
                        ) / eq
                        measures["currency_exposure_after"] = f"{ex:.6f}"
                        if ex > lim.max_currency_exposure:
                            veto(Veto.CURRENCY_EXPOSURE, f"{sheet.currency} would be {ex:.2%}")
                elif sheet.quantity > acct.position_quantity:
                    veto(
                        Veto.INSUFFICIENT_POSITION,
                        f"sell {sheet.quantity} > unreserved holding {acct.position_quantity}",
                    )
                t = (acct.turnover_today_base + value_base) / eq
                measures["turnover_after"] = f"{t:.6f}"
                if t > lim.max_daily_turnover:
                    veto(Veto.TURNOVER, f"daily turnover would be {t:.2%}")
            if mkt.spread_bps is None:
                if live_mode:
                    veto(Veto.COST_UNKNOWN, "no quoted spread to estimate cost")
            else:
                cost = mkt.spread_bps / 2 + (mkt.fee_per_order / gross * 10000 if gross else 0)
                measures["cost_bps"] = f"{cost:.2f}"
                if cost > lim.max_cost_bps:
                    veto(Veto.COST, f"estimated cost {cost:.1f} bps")
        if acct.orders_last_minute + 1 > lim.max_orders_per_minute:
            veto(Veto.ORDER_RATE, f"{acct.orders_last_minute} orders in the last minute")
        if mkt.adv_quantity is None or mkt.adv_quantity <= 0:
            if live_mode:
                veto(Veto.PARTICIPATION_UNKNOWN, "no average daily volume")
        else:
            part = sheet.quantity / mkt.adv_quantity
            measures["participation"] = f"{part:.6f}"
            if part > lim.max_participation:
                veto(Veto.PARTICIPATION, f"{part:.2%} of average daily volume")

        # Controls.
        if ctl.kill_switch:
            veto(Veto.KILL_SWITCH, "global kill switch is on")
        if ctl.paused:
            veto(Veto.PAUSED, "tenant paused new submissions")
        if ctl.circuit_open and stage == "dispatch":
            veto(Veto.CIRCUIT_OPEN, "broker circuit breaker is open")

        # Authority: who agreed to this exact order.
        if stage != "shadow":
            self._authority(sheet, mode, auth, now, veto)

        # Broker and live gates.
        if stage != "shadow":
            gaps = live.broker.supports(sheet, mkt.asset_class)
            for g in gaps:
                veto(Veto.BROKER_CAPABILITY, g)
            if mode is TenantMode.PRACTICE and not live.broker.simulated:
                veto(Veto.BROKER_NOT_PAPER, f"Practice cannot route to {live.broker.broker}")
            if mode is TenantMode.LIVE_APPROVE:
                if live.broker.simulated:
                    veto(Veto.BROKER_SIMULATED, f"{live.broker.broker} is simulated")
                if not live.deployment.live_order_capability:
                    veto(Veto.LIVE_CAPABILITY_OFF, "deployment has no live order capability")
                value = (
                    Decimal(measures["order_value_base"])
                    if "order_value_base" in measures
                    else None
                )
                for g in verify_authorization(
                    live.authorization,
                    live.operator_keys,
                    now=now,
                    tenant=sheet.tenant,
                    account=sheet.account,
                    broker=live.broker.broker,
                    environment=live.deployment.environment,
                    order_value_base=value,
                ):
                    veto(Veto.OPERATOR_AUTHORIZATION, g)

        return self._decide(sheet.digest, stage, out, measures, now, facts)

    def _authority(
        self, sheet: OrderSheet, mode: TenantMode, auth: AuthorityFacts, now: datetime, veto: Any
    ) -> None:
        appr = auth.approval
        approval_ok = False
        if appr is not None:
            ok = True
            if appr.sheet_digest != sheet.digest:
                veto(Veto.APPROVAL_MISMATCH, "approval is for a different order sheet")
                ok = False
            if (appr.tenant, appr.account) != (sheet.tenant, sheet.account):
                veto(Veto.APPROVAL_MISMATCH, "approval is for a different tenant/account")
                ok = False
            if appr.expires_at <= now or appr.approved_at > now:
                veto(Veto.APPROVAL_EXPIRED, f"approval valid until {appr.expires_at.isoformat()}")
                ok = False
            if mode is TenantMode.LIVE_APPROVE:
                if appr.channel != "ui":
                    veto(Veto.APPROVAL_CHANNEL, "live orders need an explicit approval in the app")
                    ok = False
                su = auth.step_up
                if (
                    su is None
                    or appr.step_up_id is None
                    or su.step_up_id != appr.step_up_id
                    or su.user != appr.approved_by
                    or su.tenant != sheet.tenant
                    or not timedelta(0) <= appr.approved_at - su.verified_at <= STEP_UP_WINDOW
                ):
                    veto(Veto.STEP_UP_REQUIRED, "no fresh re-authentication bound to this approval")
                    ok = False
            approval_ok = ok
        if mode is TenantMode.LIVE_APPROVE:
            if appr is None:
                veto(Veto.APPROVAL_MISSING, "every live order needs its own approval")
        elif mode is TenantMode.PRACTICE and not approval_ok:
            consent_ok = (
                sheet.rule_id is not None
                and auth.consent_rule_version is not None
                and auth.consent_rule_version == sheet.rule_version
                and (auth.consent_expires_at is None or auth.consent_expires_at > now)
            )
            if not consent_ok and appr is None:
                veto(
                    Veto.CONSENT_MISSING,
                    "no current standing consent for this rule version and no approval",
                )

    def _decide(
        self,
        subject: str,
        stage: str,
        out: list[Finding],
        measures: dict[str, str],
        now: datetime,
        facts: Any,
    ) -> RiskDecision:
        fd = facts_digest(facts)
        vetoes = tuple(sorted(set(out), key=lambda f: (f.code.value, f.detail)))
        body = {
            "subject": subject,
            "stage": stage,
            "vetoes": [[f.code.value, f.detail] for f in vetoes],
            "measures": measures,
            "evaluated_at": now.isoformat(),
            "policy_version": self.policy_version,
            "facts_digest": fd,
        }
        decision = RiskDecision(
            decision_id="rd-" + hashlib.sha256(canonical_json(body)).hexdigest()[:24],
            subject=subject,
            stage=stage,
            allowed=not vetoes,
            vetoes=vetoes,
            measures=measures,
            evaluated_at=now,
            policy_version=self.policy_version,
            facts_digest=fd,
        )
        self.journal.record(decision, facts)
        return decision

    # -- mode changes ---------------------------------------------------------------------------

    def check_mode_change(
        self,
        *,
        tenant: str,
        account: str,
        current: TenantMode,
        target: TenantMode,
        now: datetime,
        read_connection_verified: bool,
        live: LiveFacts,
    ) -> RiskDecision:
        """Moving toward less risk (to PRACTICE, or down the live ladder) is always allowed.
        Moving up needs evidence for the new mode."""
        out: list[Finding] = []
        order = [
            TenantMode.PRACTICE,
            TenantMode.LIVE_OBSERVE,
            TenantMode.LIVE_SHADOW,
            TenantMode.LIVE_APPROVE,
        ]
        if order.index(target) > order.index(current):
            if target in (TenantMode.LIVE_OBSERVE, TenantMode.LIVE_SHADOW, TenantMode.LIVE_APPROVE):
                if not read_connection_verified:
                    out.append(
                        Finding(
                            Veto.READ_CONNECTION_UNVERIFIED,
                            "no verified read connection with real account and market data",
                        )
                    )
            if target is TenantMode.LIVE_APPROVE:
                if not live.deployment.live_order_capability:
                    out.append(
                        Finding(Veto.LIVE_CAPABILITY_OFF, "deployment has no live order capability")
                    )
                for g in verify_authorization(
                    live.authorization,
                    live.operator_keys,
                    now=now,
                    tenant=tenant,
                    account=account,
                    broker=live.broker.broker,
                    environment=live.deployment.environment,
                ):
                    out.append(Finding(Veto.OPERATOR_AUTHORIZATION, g))
                if live.broker.connection_scope != "TRADE":
                    out.append(
                        Finding(
                            Veto.BROKER_CAPABILITY, f"{live.broker.broker} connection is read-only"
                        )
                    )
        facts = {
            "tenant": tenant,
            "account": account,
            "current": current.value,
            "target": target.value,
            "read_connection_verified": read_connection_verified,
            "live": _plain(live),
        }
        return self._decide(f"mode:{tenant}:{target.value}", "mode", out, {}, now, facts)
