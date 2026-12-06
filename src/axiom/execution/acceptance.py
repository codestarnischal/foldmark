"""E1 acceptance run on the SYNTHETIC fixture: compare the ledger with hand-computed expectations.

Scenarios: the onboarding drift rebalance ($2,000 sample portfolio), a known momentum candidate,
a stale-data block, a no-trade (cost exceeds edge) decision, and a restart that must reproduce the
same cash and holdings without appending events.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import yaml

from axiom.execution.decisions import run_drift_rule, run_momentum_scan
from axiom.execution.engine import PracticeEngine
from axiom.execution.fixtures import MarketStream, close_time, decision_time
from axiom.execution.ledger import Ledger
from axiom.execution.state import AccountState
from axiom.paths import repo_root

FIXTURE_DIR = Path("tests/fixtures/synthetic_market_v1")


@dataclass
class Check:
    name: str
    expected: Any
    actual: Any

    @property
    def passed(self) -> bool:
        return self.expected == self.actual


@dataclass
class AcceptanceReport:
    checks: list[Check] = field(default_factory=list)
    decisions: dict[str, Any] = field(default_factory=dict)

    def add(self, name: str, expected: Any, actual: Any) -> None:
        self.checks.append(Check(name, expected, actual))

    @property
    def passed(self) -> bool:
        return all(c.passed for c in self.checks)


def _cash(st: AccountState, ccy: str) -> dict[str, str]:
    b = st.bucket(ccy)
    return {
        "available": str(b.available),
        "reserved": str(b.reserved),
        "unsettled": str(b.unsettled),
    }


def _q(v: str | Decimal) -> str:
    return format(Decimal(v).normalize(), "f")


def _positions(st: AccountState) -> dict[str, str]:
    return {k: _q(v) for k, v in sorted(st.positions.items())}


def _norm(d: dict[str, str]) -> dict[str, str]:
    return {k: _q(v) for k, v in sorted(d.items())}


def build_engine(ledger_path: Path, root: Path | None = None) -> PracticeEngine:
    root = root or repo_root()
    return PracticeEngine(Ledger(ledger_path), MarketStream(root / FIXTURE_DIR))


def run_acceptance(ledger_path: Path, root: Path | None = None) -> AcceptanceReport:
    """Run all scenarios on a NEW ledger file (refuses to touch an existing one)."""
    root = root or repo_root()
    if ledger_path.exists():
        raise FileExistsError(
            f"{ledger_path} exists; acceptance runs need a fresh disposable ledger"
        )
    exp = yaml.safe_load((root / FIXTURE_DIR / "expected.yaml").read_text())
    eng = build_engine(ledger_path, root)
    days = eng.market.session_dates
    rep = AcceptanceReport()
    T, D = "demo-user", Decimal

    # -- onboarding drift rebalance ------------------------------------------------------------
    ob = exp["onboarding"]
    A = ob["account"]
    t0 = decision_time(days[ob["seed_session"]])
    eng.open_account(T, A, "PRACTICE", t0)
    eng.seed_sample(T, A, {k: D(v) for k, v in ob["seed_positions"].items()}, {}, t0)
    v0 = eng.valuation(eng.state(T, A), t0)
    rep.add("onboarding.initial_total_cad", ob["initial_total_cad"], v0["total_cad"])
    w0 = D(next(p["weight"] for p in v0["positions"] if p["instrument_id"] == "syn:us-broad"))
    rep.add("onboarding.initial_us_weight", ob["initial_us_weight"], f"{w0:.4f}")
    r = ob["rule"]
    eng.consent_rule(
        T,
        A,
        r["rule_id"],
        r["version"],
        {
            "kind": "drift-rebalance",
            "model_id": "rule:drift-rebalance-v1",
            "scope": ["syn:us-broad", "syn:ca-broad"],
            "target_weight": r["target_weight"],
            "upper_band": r["upper_band"],
            "overweight_instrument": "syn:us-broad",
            "underweight_instrument": "syn:ca-broad",
            "max_order_value": "500",
            "max_position_weight": "1.0",
        },
        expires_at=t0 + timedelta(days=90),
        at=t0,
    )
    t1 = decision_time(days[ob["decision_session"]])
    dec = run_drift_rule(eng, T, A, r["rule_id"], t1)
    rep.decisions["onboarding"] = dec
    rep.add("onboarding.decision_action", "REBALANCE", dec["action"])
    rep.add("onboarding.sell_quantity", ob["sell_quantity"], dec["plan"]["sell"]["quantity"])
    s1 = ob["after_sell_fill"]
    t2 = close_time(days[s1["session"]]) + timedelta(minutes=30)
    eng.advance(T, A, t2)
    st = eng.state(T, A)
    rep.add("onboarding.after_sell.positions", _norm(s1["positions"]), _positions(st))
    rep.add("onboarding.after_sell.usd", s1["cash"]["USD"], _cash(st, "USD"))
    rep.add(
        "onboarding.after_sell.plan_status", s1["plan_status"], eng.plan_status(st, dec["plan_id"])
    )
    rep.add("onboarding.after_sell.total_cad", s1["total_cad"], eng.valuation(st, t2)["total_cad"])
    sells = [e["payload"] for e in eng.ledger.events(T, A) if e["kind"] == "FILL"]
    rep.add(
        "onboarding.sell_fill_session",
        s1["sell_fill_session"],
        sells[0]["event_session"] if sells else None,
    )
    s2 = ob["after_settlement_and_buy"]
    t3 = close_time(days[s2["session"]]) + timedelta(minutes=30)
    eng.advance(T, A, t3)
    st = eng.state(T, A)
    v3 = eng.valuation(st, t3)
    fx = [e for e in eng.ledger.events(T, A) if e["kind"] == "FX_CONVERTED"]
    rep.add(
        "onboarding.fx",
        [s2["fx"]["fee_cad"], s2["fx"]["net_cad"]],
        [fx[0]["payload"]["fee"], fx[0]["payload"]["to_amount"]] if fx else None,
    )
    buys = [
        e
        for e in eng.ledger.events(T, A)
        if e["kind"] == "FILL"
        and e["payload"]["order_id"].startswith("ord-")
        and st.orders[e["payload"]["order_id"]].side == "BUY"
    ]
    rep.add(
        "onboarding.buy",
        [s2["buy"]["quantity"], s2["buy"]["price"]],
        [_q(buys[0]["payload"]["quantity"]), buys[0]["payload"]["price"]] if buys else None,
    )
    rep.add(
        "onboarding.buy_fill_session",
        s2["buy_fill_session"],
        buys[0]["payload"]["event_session"] if buys else None,
    )
    evsA = eng.ledger.events(T, A)
    settle = [e for e in evsA if e["kind"] == "SETTLEMENT"]
    rep.add(
        "onboarding.settlement_at_utc",
        s2["settlement_at_utc"],
        settle[0]["occurred_at"] if settle else None,
    )
    want = s2["event_order"]
    seq = [e["kind"] for e in evsA if e["kind"] in set(want)]
    first_fill = seq.index("FILL") if "FILL" in seq else 0
    rep.add("onboarding.event_order", want, seq[first_fill:])
    rep.add("onboarding.final.positions", _norm(s2["positions"]), _positions(st))
    rep.add("onboarding.final.cad", s2["cash"]["CAD"], _cash(st, "CAD"))
    rep.add("onboarding.final.usd", s2["cash"]["USD"], _cash(st, "USD"))
    rep.add("onboarding.final.total_cad", s2["total_cad"], v3["total_cad"])
    us = next(p for p in v3["positions"] if p["instrument_id"] == "syn:us-broad")
    rep.add("onboarding.final.us_value_cad", s2["us_value_cad"], us["value_cad"])
    rep.add("onboarding.final.us_weight", s2["us_weight"], us["weight"])
    rep.add("onboarding.final.fees_cad", s2["fees_cad"], st.fees.get("CAD"))
    rep.add("onboarding.final.plan_status", s2["plan_status"], eng.plan_status(st, dec["plan_id"]))

    # -- practice scan: known candidate, stale block, fill, no-trade ---------------------------
    ps = exp["practice_scan"]
    B = ps["account"]
    t0b = decision_time(days[0])
    eng.open_account(T, B, "PRACTICE", t0b)
    eng.deposit(T, B, "CAD", D(ps["deposit_cad"]), t0b, "deposit:practice-scan:0")
    rr = ps["rule"]
    universe = [
        "syn:us-broad",
        "syn:ca-broad",
        "syn:alpha",
        "syn:beta",
        "syn:gamma",
        "syn:delta",
        "syn:thin",
        "syn:omega",
    ]
    eng.consent_rule(
        T,
        B,
        rr["rule_id"],
        rr["version"],
        {
            "kind": "momentum-scan",
            "model_id": rr["model_id"],
            "universe": universe,
            "scope": universe,
            "min_edge": rr["min_edge"],
            "max_order_value": rr["max_order_value"],
            "max_position_weight": rr["max_position_weight"],
            "max_new_positions": rr["max_new_positions"],
        },
        expires_at=t0b + timedelta(days=120),
        at=t0b,
    )
    cd = ps["candidate_decision"]
    t40 = decision_time(days[cd["session"]])
    d40 = run_momentum_scan(eng, T, B, rr["rule_id"], t40)
    rep.decisions["candidate"] = d40
    rep.add("scan.candidate.universe_counts", cd["universe_counts"], d40["universe_counts"])
    rows = {r_["instrument_id"]: r_ for r_ in d40["instruments"]}
    beta = rows["syn:beta"]
    rep.add(
        "scan.stale_block",
        [cd["stale_block"]["reason"], cd["stale_block"]["age_sessions"]],
        [beta["reasons"][0][0], beta.get("age_sessions")],
    )
    al = rows["syn:alpha"]
    rep.add(
        "scan.candidate",
        [cd["candidate"]["status"], cd["candidate"]["expected_net_20"]],
        [al["status"], al.get("expected_net_20")],
    )
    ce = cd["cost_exceeds_edge"]
    g = rows[ce["instrument"]]
    rep.add(
        "scan.cost_exceeds_edge",
        ["COST_EXCEEDS_EDGE", ce["expected_gross_20"], ce["expected_net_20"]],
        [g["reasons"][0][0], g.get("expected_gross_20"), g.get("expected_net_20")],
    )
    rep.add(
        "scan.edge_below_minimum",
        sorted(cd["edge_below_minimum"]),
        sorted(
            i
            for i, r_ in rows.items()
            if r_.get("reasons") and r_["reasons"][0][0] == "EDGE_BELOW_MINIMUM"
        ),
    )
    o = d40["orders"][0] if d40["orders"] else {}
    st = eng.state(T, B)
    order = st.orders.get(o.get("order_id", ""), None)
    rep.add(
        "scan.order",
        [cd["order"]["quantity"], cd["order"]["est_price"], cd["order"]["reserve"]],
        [o.get("quantity"), o.get("est_price"), order.reserve_remaining if order else None],
    )
    rep.add("scan.cash_after_accept", cd["cash_after_accept"]["CAD"], _cash(st, "CAD"))
    af = ps["after_fill"]
    t41 = close_time(days[af["session"]]) + timedelta(minutes=30)
    eng.advance(T, B, t41)
    st = eng.state(T, B)
    fills = [e["payload"] for e in eng.ledger.events(T, B) if e["kind"] == "FILL"]
    rep.add(
        "scan.fill",
        [
            af["fill"]["quantity"],
            af["fill"]["price"],
            af["fill"]["value"],
            af["fill"]["slippage_cost"],
        ],
        [fills[0]["quantity"], fills[0]["price"], fills[0]["value"], fills[0]["slippage_cost"]]
        if fills
        else None,
    )
    rep.add("scan.after_fill.cash", af["cash"]["CAD"], _cash(st, "CAD"))
    rep.add("scan.after_fill.positions", _norm(af["positions"]), _positions(st))
    rep.add("scan.fill_session", af["fill_session"], fills[0]["event_session"] if fills else None)
    nt = ps["no_trade_decision"]
    t60 = decision_time(days[nt["session"]])
    eng.advance(T, B, t60)
    d60 = run_momentum_scan(eng, T, B, rr["rule_id"], t60)
    rep.decisions["no_trade"] = d60
    rows60 = {r_["instrument_id"]: r_ for r_ in d60["instruments"]}
    rep.add("no_trade.action", nt["action"], d60["action"])
    rep.add(
        "no_trade.held",
        [nt["held"]["status"], nt["held"]["expected_net_20"]],
        [rows60["syn:alpha"]["status"], rows60["syn:alpha"].get("expected_net_20")],
    )
    ce60 = nt["cost_exceeds_edge"]
    g60 = rows60[ce60["instrument"]]
    rep.add(
        "no_trade.cost_exceeds_edge",
        ["COST_EXCEEDS_EDGE", ce60["expected_gross_20"], ce60["expected_net_20"]],
        [g60["reasons"][0][0], g60.get("expected_gross_20"), g60.get("expected_net_20")],
    )
    rep.add("no_trade.universe_counts", nt["universe_counts"], d60["universe_counts"])
    rep.add("no_trade.orders", nt["orders"], len(d60["orders"]))
    st = eng.state(T, B)
    rep.add("no_trade.cash", nt["cash"]["CAD"], _cash(st, "CAD"))
    rep.add("no_trade.positions", _norm(nt["positions"]), _positions(st))
    rep.add("no_trade.total_cad", nt["total_cad"], eng.valuation(st, t60)["total_cad"])

    # -- restart: a new engine on the same file ------------------------------------------------
    before = {(T, a): (eng.state(T, a).state_hash(), len(eng.ledger.events(T, a))) for a in (A, B)}
    eng.ledger.close()
    eng2 = build_engine(ledger_path, root)
    end = close_time(days[-1]) + timedelta(hours=1)
    for a in (A, B):
        st2 = eng2.state(T, a)  # replay + reconcile against stored snapshot
        rep.add(f"restart.{a}.state_hash", before[(T, a)][0], st2.state_hash())
        eng2.advance(T, a, end)
        rep.add(
            f"restart.{a}.appended_events_on_rerun",
            exp["restart"]["appended_events_on_rerun"],
            len(eng2.ledger.events(T, a)) - before[(T, a)][1],
        )
    stA, stB = eng2.state(T, A), eng2.state(T, B)
    rep.add(
        "restart.onboarding.positions",
        _norm(ob["after_settlement_and_buy"]["positions"]),
        _positions(stA),
    )
    rep.add("restart.practice.cash", ps["no_trade_decision"]["cash"]["CAD"], _cash(stB, "CAD"))
    eng2.ledger.verify_chain()
    eng2.ledger.close()
    return rep


def render(rep: AcceptanceReport) -> str:
    lines = ["E1 acceptance (SYNTHETIC fixture synthetic_market_v1)", ""]
    for c in rep.checks:
        mark = "PASS" if c.passed else "FAIL"
        lines.append(
            f"  [{mark}] {c.name}: {c.actual}" + ("" if c.passed else f"  (expected {c.expected})")
        )
    n = sum(c.passed for c in rep.checks)
    lines += ["", f"{n}/{len(rep.checks)} checks passed -> {'PASS' if rep.passed else 'FAIL'}"]
    return "\n".join(lines)


def explain(decision: dict[str, Any]) -> str:
    """Plain-language explanation built only from the stored decision record."""
    if "universe_counts" not in decision:
        inp = decision.get("inputs", {})
        out = [
            f"As of {decision['as_of']} ({decision['data_evidence']} data, rule {decision['rule_id']}"
            f" v{decision['rule_version']}, model {decision['model_id']}):",
            f"  observed weight {decision.get('observed_weight')}; target {inp.get('target_weight')},"
            f" upper band {inp.get('upper_band')}; portfolio CAD {inp.get('valuation', {}).get('total_cad')}",
        ]
        out += [f"  {code}: {txt}" for code, txt in decision.get("reasons", [])]
        plan = decision.get("plan")
        if plan:
            out.append(
                f"  Plan: sell {plan['sell']['quantity']} {plan['sell']['instrument_id']}"
                f" (about CAD {plan['sell']['est_value_cad']}), then buy {plan['buy']['instrument_id']}"
                f" with the settled proceeds; estimated FX cost CAD {plan['est_costs_cad']}"
            )
        out.append(f"  Action: {decision['action']}")
        return "\n".join(out)
    c = decision["universe_counts"]
    out = [
        f"As of {decision['as_of']} ({decision['data_evidence']} data, model {decision['model_id']}):",
        f"  requested {c['requested']}, unknown {c['unknown']}, available {c['available']}, eligible {c['eligible']},"
        f" fresh {c['fresh']}, stale {c['stale']}, shortlisted {c['shortlisted']}",
    ]
    for r in decision["instruments"]:
        why = "; ".join(f"{code}: {txt}" for code, txt in r.get("reasons", []))
        out.append(f"  {r['instrument_id']:<14} {r.get('status', ''):<11} {why}")
    out.append(
        f"  Action: {decision['action']}"
        + (
            " (no orders: no expected return cleared costs plus the minimum edge)"
            if decision["action"] == "ABSTAIN"
            else ""
        )
    )
    return "\n".join(out)
