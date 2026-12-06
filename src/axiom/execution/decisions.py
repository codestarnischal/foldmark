"""Rule evaluation: candidate buy / hold / abstain decisions with reason codes.

Each evaluation writes one immutable DECISION_RECORDED event containing its exact inputs (quotes
with observation dates and ages, FX, valuation), outputs per instrument, reason codes, and the
model/rule versions, so a no-trade decision can be explained later from the record alone.

``fixture-momentum-v1`` is a SYNTHETIC-fixture model only (20-session expected return = 0.1 x the
trailing 20-session return). It is not a validated forecast: EXP-0003 found no post-1999 value in
momentum location information, and the policy allowlist forbids it on real data.
"""

from __future__ import annotations

import hashlib
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any

from axiom.execution import policy as pol
from axiom.execution.engine import BPS, EngineError, PracticeEngine
from axiom.execution.fixtures import close_time
from axiom.execution.money import cents, floor_qty, fx_fee_base_cad
from axiom.execution.state import AccountState

MOMENTUM_WINDOW = 20
MOMENTUM_SHRINK = Decimal("0.1")


def _expiry_next_close(engine: PracticeEngine, at: datetime) -> datetime:
    nxt = [d for d in engine.market.session_dates if close_time(d) > at]
    return close_time(nxt[0]) + timedelta(minutes=1) if nxt else at


def _decision_id(tenant: str, account: str, rule_id: str, at: datetime, version: int) -> str:
    """Deterministic: re-running the same evaluation on the same state replays, never duplicates."""
    h = hashlib.sha256(f"{tenant}|{account}|{rule_id}|{at.isoformat()}|{version}".encode())
    return "dec-" + h.hexdigest()[:12]


def _record(
    engine: PracticeEngine, tenant: str, account: str, record: dict[str, Any], at: datetime
) -> None:
    engine.record(
        tenant, account, [("DECISION_RECORDED", record)], at, f"decision:{record['decision_id']}"
    )


def run_drift_rule(
    engine: PracticeEngine,
    tenant: str,
    account: str,
    rule_id: str,
    at: datetime,
    execute: bool = True,
) -> dict[str, Any]:
    """Evaluate a target-drift rule at ``at`` and record the decision.

    ``execute=True`` (an AUTOMATIC Practice rule) runs the plan at once; ``execute=False``
    (REVIEW_FIRST) records a proposal that ``approve_proposal`` can run until it expires, provided
    the account has not changed since the decision.
    """
    st = engine.catch_up(tenant, account, at)
    rule = st.rules[rule_id]
    prm = rule["params"]
    decision_id = _decision_id(tenant, account, rule_id, at, st.version)
    val = engine.valuation(st, at)
    total = Decimal(val["total_cad"])
    over = prm["overweight_instrument"]
    under = prm["underweight_instrument"]
    lines = {ln["instrument_id"]: ln for ln in val["positions"]}
    stale = [
        i
        for i, ln in lines.items()
        if ln["age_sessions"] is None or ln["age_sessions"] > engine.limits.max_quote_age_sessions
    ]
    w = Decimal(lines[over]["value_cad"]) / total if over in lines and total else Decimal(0)
    rec: dict[str, Any] = {
        "decision_id": decision_id,
        "rule_id": rule_id,
        "rule_version": rule["version"],
        "model_id": prm["model_id"],
        "as_of": at.isoformat(),
        "account_version": st.version,
        "data_evidence": engine.evidence,
        "inputs": {
            "valuation": val,
            "target_weight": prm["target_weight"],
            "upper_band": prm["upper_band"],
        },
        "observed_weight": str(w.quantize(Decimal("0.0001"))),
        "action": "HOLD",
        "reasons": [],
    }
    if stale:
        rec["action"] = "ABSTAIN"
        rec["reasons"] = [[pol.Reason.STALE_QUOTE.value, f"stale quotes: {stale}"]]
    elif w <= Decimal(prm["upper_band"]):
        rec["reasons"] = [
            [pol.Reason.WITHIN_BAND.value, f"weight {w:.4f} <= band {prm['upper_band']}"]
        ]
    else:
        target_value = total * Decimal(prm["target_weight"])
        sell_cad = Decimal(lines[over]["value_cad"]) - target_value
        price_local = Decimal(lines[over]["price"])
        ccy = lines[over]["currency"]
        to_ccy = engine.market.instruments[under].currency.value
        price_cad = engine.to_base(ccy, price_local, at)
        ins = engine.market.instruments[over]
        qty = floor_qty(sell_cad / price_cad, ins.fractional)
        drift = f"weight {w:.4f} > band {prm['upper_band']}; target {prm['target_weight']}"
        if qty <= 0:
            rec["action"] = "HOLD"
            rec["reasons"] = [
                [pol.Reason.TARGET_DRIFT.value, drift],
                [
                    pol.Reason.BELOW_TRADABLE_INCREMENT.value,
                    f"excess CAD {cents(sell_cad)} is less than one tradable unit of {over}",
                ],
            ]
        else:
            est_sell_px = engine.est_fill_price(over, "SELL", price_local)
            est_proceeds = cents(qty * est_sell_px)
            rate, _ = engine.fx_rate(at)
            if ccy != to_ccy:
                if rate is None:
                    raise EngineError("no FX rate available")
                est_fx_fee = engine.costs.fx_fee(fx_fee_base_cad(ccy, est_proceeds, rate))
            else:
                est_fx_fee = Decimal("0.00")
            est_slip = cents(qty * (price_local - est_sell_px))
            rec.update(
                {
                    "action": "REBALANCE",
                    "reasons": [[pol.Reason.TARGET_DRIFT.value, drift]],
                    "proposal_expires_at": _expiry_next_close(engine, at).isoformat(),
                    "plan": {
                        "sell": {
                            "instrument_id": over,
                            "quantity": str(qty),
                            "currency": ccy,
                            "ref_price": str(price_local),
                            "est_value_cad": str(cents(qty * price_cad)),
                        },
                        "buy": {"instrument_id": under, "currency": to_ccy},
                        "est_costs_cad": str(est_fx_fee + cents(engine.to_base(ccy, est_slip, at))),
                        "est_costs_detail": {
                            "fx_fee_cad": str(est_fx_fee),
                            "sell_spread_slippage_local": str(est_slip),
                            "buy_spread_slippage": "per CostConfig at the buy fill",
                        },
                    },
                }
            )
    _record(engine, tenant, account, rec, at)
    if rec["action"] == "REBALANCE" and execute:
        oid, res = approve_proposal(engine, tenant, account, rec, at)
        rec["plan_id"], rec["sell_order_id"], rec["policy"] = (
            f"plan-{decision_id[4:]}",
            oid,
            res.reasons,
        )
    return rec


def approve_proposal(
    engine: PracticeEngine, tenant: str, account: str, rec: dict[str, Any], at: datetime
) -> tuple[str | None, pol.PolicyResult]:
    """Run a recorded REBALANCE proposal as a multi-leg plan (sell -> settle -> FX -> buy).

    The sell intent is pinned to the account version right after the decision was recorded, so
    any change to the account in between (a fill, deposit, pause, consent change...) is vetoed by
    the policy gate with ACCOUNT_VERSION_CHANGED and the proposal must be evaluated again.
    """
    if rec.get("action") != "REBALANCE":
        raise EngineError(f"decision {rec['decision_id']} has no plan to approve")
    decision_id = rec["decision_id"]
    plan_id = f"plan-{decision_id[4:]}"
    sell, buy = rec["plan"]["sell"], rec["plan"]["buy"]
    plan = {
        "plan_id": plan_id,
        "decision_id": decision_id,
        "rule_id": rec["rule_id"],
        "rule_version": rec["rule_version"],
        "model_id": rec["model_id"],
        "sell_instrument": sell["instrument_id"],
        "buy_instrument": buy["instrument_id"],
        "from_currency": sell["currency"],
        "to_currency": buy["currency"],
    }
    intent = pol.OrderIntent(
        instrument_id=sell["instrument_id"],
        side="SELL",
        currency=sell["currency"],
        quantity=Decimal(sell["quantity"]),
        notional=None,
        est_price=Decimal(sell["ref_price"]),
        rule_id=rec["rule_id"],
        rule_version=int(rec["rule_version"]),
        model_id=rec["model_id"],
        data_evidence=engine.evidence,
        account_version=int(rec["account_version"]) + 1,
        expires_at=datetime.fromisoformat(rec["proposal_expires_at"]),
        plan_id=plan_id,
        decision_id=decision_id,
    )
    return engine.create_plan(tenant, account, plan, intent, at)


def scan_universe(
    engine: PracticeEngine, st: AccountState, prm: dict[str, Any], at: datetime
) -> tuple[list[dict[str, Any]], dict[str, int]]:
    """Read-only per-instrument coverage, forecast and eligibility at ``at`` (no ledger writes)."""
    rows: list[dict[str, Any]] = []
    counts = {
        "requested": 0,
        "unknown": 0,
        "available": 0,
        "eligible": 0,
        "fresh": 0,
        "stale": 0,
        "shortlisted": 0,
    }
    for iid in prm["universe"]:
        counts["requested"] += 1
        row: dict[str, Any] = {"instrument_id": iid}
        rows.append(row)
        ins = engine.market.instruments.get(iid)
        if ins is None:
            counts["unknown"] += 1
            row.update(
                status="UNKNOWN",
                reasons=[[pol.Reason.DATA_UNAVAILABLE.value, "not in instrument master"]],
            )
            continue
        hist = engine.market.history(iid, at)
        if not hist:
            row.update(
                status="UNAVAILABLE",
                reasons=[[pol.Reason.DATA_UNAVAILABLE.value, "no observations"]],
            )
            continue
        counts["available"] += 1
        last = hist[-1]
        age = engine.market.sessions_old(last.session_date, at)
        row.update(
            last_close=str(last.close),
            last_date=last.session_date.isoformat(),
            available_at=last.available_at.isoformat(),
            age_sessions=age,
        )
        if len(hist) <= MOMENTUM_WINDOW:
            row.update(
                status="INELIGIBLE",
                reasons=[[pol.Reason.DATA_UNAVAILABLE.value, "insufficient history"]],
            )
            continue
        counts["eligible"] += 1
        if age > engine.limits.max_quote_age_sessions:
            counts["stale"] += 1
            row.update(
                status="BLOCKED",
                reasons=[[pol.Reason.STALE_QUOTE.value, f"last observation {age} sessions old"]],
            )
            continue
        counts["fresh"] += 1
        mom = last.close / hist[-1 - MOMENTUM_WINDOW].close - 1
        gross = MOMENTUM_SHRINK * mom
        cost = 2 * engine.costs.side_cost_bps(ins.asset_class) * BPS
        if ins.currency.value != st.base_currency:
            cost += 2 * engine.costs.fx_fee_rate
        net = gross - cost
        row.update(
            momentum_20=f"{mom:.6f}",
            expected_gross_20=f"{gross:.6f}",
            est_round_trip_cost=f"{cost:.6f}",
            expected_net_20=f"{net:.6f}",
            horizon_sessions=MOMENTUM_WINDOW,
            currency=ins.currency.value,
        )
        if st.qty(iid) > 0:
            row.update(
                status="HOLD",
                reasons=[[pol.Reason.HOLD_EXISTING.value, f"held; expected net {net:.4%}"]],
            )
        elif net > Decimal(prm["min_edge"]):
            counts["shortlisted"] += 1
            row.update(
                status="CANDIDATE",
                reasons=[
                    [
                        pol.Reason.SIGNAL_SELECTED.value,
                        f"expected net {net:.4%} > min {Decimal(prm['min_edge']):.4%}",
                    ]
                ],
            )
        elif gross > Decimal(prm["min_edge"]):
            row.update(
                status="ABSTAIN",
                reasons=[
                    [
                        pol.Reason.COST_EXCEEDS_EDGE.value,
                        f"expected {gross:.4%} - costs {cost:.4%} = {net:.4%} <= min edge {Decimal(prm['min_edge']):.4%}",
                    ]
                ],
            )
        else:
            row.update(
                status="ABSTAIN",
                reasons=[
                    [
                        pol.Reason.EDGE_BELOW_MINIMUM.value,
                        f"expected {gross:.4%} before costs <= min edge {Decimal(prm['min_edge']):.4%}",
                    ]
                ],
            )
    return rows, counts


def run_momentum_scan(
    engine: PracticeEngine, tenant: str, account: str, rule_id: str, at: datetime
) -> dict[str, Any]:
    st = engine.catch_up(tenant, account, at)
    rule = st.rules[rule_id]
    prm = rule["params"]
    decision_id = _decision_id(tenant, account, rule_id, at, st.version)
    val = engine.valuation(st, at)
    equity = Decimal(val["total_cad"])
    rows, counts = scan_universe(engine, st, prm, at)
    cands = sorted(
        [r for r in rows if r.get("status") == "CANDIDATE"],
        key=lambda r: Decimal(r["expected_net_20"]),
        reverse=True,
    )
    rec: dict[str, Any] = {
        "decision_id": decision_id,
        "rule_id": rule_id,
        "rule_version": rule["version"],
        "model_id": prm["model_id"],
        "model_note": "fixture-momentum-v1: SYNTHETIC-only illustrative model; not validated",
        "as_of": at.isoformat(),
        "data_evidence": engine.evidence,
        "universe_counts": counts,
        "instruments": rows,
        "inputs": {"valuation": val},
        "orders": [],
    }
    rec["action"] = "BUY" if cands else "ABSTAIN"
    _record(engine, tenant, account, rec, at)
    for c in cands[: int(prm["max_new_positions"])]:
        iid = c["instrument_id"]
        ins = engine.market.instruments[iid]
        ref = Decimal(c["last_close"])
        est_px = engine.est_fill_price(iid, "BUY", ref)
        st = engine.state(tenant, account)
        budget = min(
            Decimal(prm["max_order_value"]),
            Decimal(prm["max_position_weight"]) * equity,
            st.bucket(ins.currency.value).available,
        )
        qty = floor_qty(budget / est_px, ins.fractional)
        intent = pol.OrderIntent(
            instrument_id=iid,
            side="BUY",
            currency=ins.currency.value,
            quantity=qty,
            notional=None,
            est_price=est_px,
            rule_id=rule_id,
            rule_version=int(rule["version"]),
            model_id=prm["model_id"],
            data_evidence=engine.evidence,
            account_version=st.version,
            expires_at=_expiry_next_close(engine, at),
            decision_id=decision_id,
        )
        oid, res = engine.submit(tenant, account, intent, at, f"scan:{decision_id}:{iid}")
        rec["orders"].append(
            {
                "instrument_id": iid,
                "quantity": str(qty),
                "est_price": str(est_px),
                "est_cost_cad": str(cents(qty * (est_px - ref))),
                "order_id": oid,
                "policy": res.reasons,
            }
        )
    return rec
