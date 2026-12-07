"""Independent, deterministic execution policy gate (BUILD_SPEC §5).

Runs when a proposal is made AND again at the execution boundary, so a pause, a revoked or changed
consent, an expired proposal or stale inputs that appear in between still block the order. The
gate never sizes or selects trades; it can only approve or veto, with reason codes.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from enum import StrEnum

from axiom.execution.state import AccountState, Mode

POLICY_VERSION = "practice-policy-v1"  # bump on any change to the checks below


class Reason(StrEnum):
    # decision-level outcomes
    SIGNAL_SELECTED = "SIGNAL_SELECTED"
    TARGET_DRIFT = "TARGET_DRIFT"
    WITHIN_BAND = "WITHIN_BAND"
    COST_EXCEEDS_EDGE = "COST_EXCEEDS_EDGE"  # positive edge before costs, removed by costs
    EDGE_BELOW_MINIMUM = "EDGE_BELOW_MINIMUM"  # no sufficient edge even before costs
    HOLD_EXISTING = "HOLD_EXISTING"
    DATA_UNAVAILABLE = "DATA_UNAVAILABLE"
    BELOW_TRADABLE_INCREMENT = "BELOW_TRADABLE_INCREMENT"  # drift smaller than one tradable unit
    # policy vetoes
    STALE_QUOTE = "STALE_QUOTE"
    STALE_FX = "STALE_FX"
    INSUFFICIENT_SETTLED_CASH = "INSUFFICIENT_SETTLED_CASH"
    OUTSIDE_POLICY = "OUTSIDE_POLICY"
    REGISTRY_MODEL_UNAVAILABLE = "REGISTRY_MODEL_UNAVAILABLE"
    CONSENT_REQUIRED = "CONSENT_REQUIRED"
    PAUSED = "PAUSED"
    ACCOUNT_VERSION_CHANGED = "ACCOUNT_VERSION_CHANGED"
    PROPOSAL_EXPIRED = "PROPOSAL_EXPIRED"
    MODE_NOT_PERMITTED = "MODE_NOT_PERMITTED"


# Models allowed to drive Practice orders, keyed by the evidence class of the data they run on.
# No forecasting model is validated on real data (research/MODEL_REGISTRY.md), so the real-data
# allowlist is empty: a forecast-driven Practice order on real data is vetoed.
MODEL_ALLOWLIST: dict[str, set[str]] = {
    "SYNTHETIC": {"rule:drift-rebalance-v1", "fixture-momentum-v1"},
    "REAL": {"rule:drift-rebalance-v1"},
}


@dataclass(frozen=True)
class PolicyLimits:
    max_quote_age_sessions: int = 1
    max_fx_age_sessions: int = 1


@dataclass(frozen=True)
class OrderIntent:
    instrument_id: str
    side: str  # BUY | SELL
    currency: str
    quantity: Decimal | None
    notional: Decimal | None
    est_price: Decimal
    rule_id: str
    rule_version: int
    model_id: str
    data_evidence: str  # SYNTHETIC | REAL
    account_version: int | None  # state.version the proposal was computed on (None = not pinned)
    expires_at: datetime
    plan_id: str | None = None
    decision_id: str | None = None


@dataclass
class PolicyResult:
    approved: bool
    reasons: list[tuple[str, str]] = field(default_factory=list)

    def codes(self) -> list[str]:
        return [c for c, _ in self.reasons]


def check(
    st: AccountState,
    intent: OrderIntent,
    *,
    now: datetime,
    quote_age_sessions: int | None,
    fx_age_sessions: int | None,
    needs_fx: bool,
    equity_base: Decimal,
    order_value_base: Decimal,
    position_value_after_base: Decimal,
    stage: str,
    limits: PolicyLimits = PolicyLimits(),
) -> PolicyResult:
    """Veto checks; every failing check is reported (not just the first)."""
    out: list[tuple[str, str]] = []
    try:
        Mode(st.mode)
    except ValueError:
        out.append((Reason.MODE_NOT_PERMITTED, f"mode {st.mode} is not executable"))
    if st.paused:
        out.append((Reason.PAUSED, "account paused: no new submissions"))
    rule = st.rules.get(intent.rule_id)
    if rule is None or rule["status"] != "ACTIVE":
        out.append((Reason.CONSENT_REQUIRED, f"no active consent for {intent.rule_id}"))
    else:
        if int(rule["version"]) != intent.rule_version:
            out.append(
                (
                    Reason.CONSENT_REQUIRED,
                    f"consent is v{rule['version']}, proposal used v{intent.rule_version}",
                )
            )
        if datetime.fromisoformat(rule["expires_at"]) <= now:
            out.append((Reason.CONSENT_REQUIRED, "consent expired; review required"))
        params = rule["params"]
        if intent.instrument_id not in params["scope"]:
            out.append((Reason.OUTSIDE_POLICY, f"{intent.instrument_id} outside rule scope"))
        if order_value_base > Decimal(params["max_order_value"]):
            out.append(
                (
                    Reason.OUTSIDE_POLICY,
                    f"order {order_value_base} > max {params['max_order_value']}",
                )
            )
        if intent.side == "BUY" and equity_base > 0:
            w = position_value_after_base / equity_base
            if w > Decimal(params["max_position_weight"]):
                out.append(
                    (
                        Reason.OUTSIDE_POLICY,
                        f"position weight {w:.4f} > {params['max_position_weight']}",
                    )
                )
    if intent.model_id not in MODEL_ALLOWLIST.get(intent.data_evidence, set()):
        out.append(
            (
                Reason.REGISTRY_MODEL_UNAVAILABLE,
                f"{intent.model_id} not allowed on {intent.data_evidence} data",
            )
        )
    if now > intent.expires_at:
        out.append(
            (Reason.PROPOSAL_EXPIRED, f"proposal expired at {intent.expires_at.isoformat()}")
        )
    if (
        stage == "proposal"
        and intent.account_version is not None
        and intent.account_version != st.version
    ):
        out.append(
            (
                Reason.ACCOUNT_VERSION_CHANGED,
                f"computed on v{intent.account_version}, account is v{st.version}",
            )
        )
    if quote_age_sessions is None:
        out.append((Reason.DATA_UNAVAILABLE, "no quote"))
    elif quote_age_sessions > limits.max_quote_age_sessions:
        out.append((Reason.STALE_QUOTE, f"quote is {quote_age_sessions} sessions old"))
    if needs_fx and (fx_age_sessions is None or fx_age_sessions > limits.max_fx_age_sessions):
        out.append((Reason.STALE_FX, f"FX age {fx_age_sessions} sessions"))
    if intent.side == "BUY":
        need = (
            intent.notional
            if intent.notional is not None
            else (intent.quantity or Decimal(0)) * intent.est_price
        )
        avail = st.bucket(intent.currency).available
        if stage == "proposal" and need > avail:
            out.append(
                (
                    Reason.INSUFFICIENT_SETTLED_CASH,
                    f"needs {intent.currency} {need:.2f}, settled {avail}",
                )
            )
    else:
        if (intent.quantity or Decimal(0)) > st.qty(intent.instrument_id):
            out.append((Reason.OUTSIDE_POLICY, "sell exceeds holdings (long-only)"))
    return PolicyResult(approved=not out, reasons=[(str(c), d) for c, d in out])
