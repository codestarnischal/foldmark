"""Ask Foldmark: seven structured flows over an allowlist of typed tools.

    message -> intent (the deterministic parser ``axiom.api.chat``; an optional language model only
    for messages the parser cannot place) -> flow -> allowlisted tool calls (READ, DRAFT or AUDIT)
    -> typed facts -> claims (every number with its source and record id) -> answer, controls and
    receipts.

=====================  ===========================================  ================================
Ask                    Tools the flow calls                         Answer carries
=====================  ===========================================  ================================
What changed today?    portfolio, valuation_at, market.closes,      change, material drivers,
                       ledger.window                                exposure, data age and source
What would you do      portfolio, rules.constraints,                ranked immutable receipts,
with the cash?         scan.candidates, forecast.records,           uncertainty, costs, the hold
                       costs.estimate, receipt.record               alternative
Keep my portfolio      portfolio, draft.mix_rule                    typed draft (target, trigger,
close to this mix                                                   scope, mode, limits, expiry),
                                                                    exact diff, one confirm control
Run it in Practice     portfolio, rules.constraints,                mode, schedule, pause control;
and show me next week  calendar.next_sessions, draft.practice_run   the run returns an activity
                                                                    receipt
Why didn't you trade?  decisions.list, decision.detail,             price age, failed check,
                       rules.constraints                            after-cost estimate, bound to
                                                                    the decision record
Approve this live      controls.state, decisions.list,              live gates; the exact Practice
trade                  decision.detail                              order sheet and its digest; an
                                                                    approval control
Pause the agent        orders.open, controls.state                  scopes paused, open orders,
                                                                    what can still fill
=====================  ===========================================  ================================

No flow changes the account. The controls an answer offers (confirm a rule, start a Practice run,
approve a Practice proposal, pause or resume) are separate API commands with their own server-side
validation and an explicit ``confirm``; nothing in this module, and no language model, can call
them. DRAFT tools save drafts that change nothing until confirmed; AUDIT tools append immutable,
content-addressed receipts.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from typing import TYPE_CHECKING, Any, TypeVar

from axiom.api import chat
from axiom.api.grounding import NUM_RE, Claims, unsupported
from axiom.api.product import ACCOUNT, DRIFT_RULE_ID, LEDGER_SOURCE, LIMITATIONS
from axiom.execution import decisions
from axiom.execution import forecast as fc
from axiom.execution import policy as pol
from axiom.execution.engine import BPS
from axiom.execution.fixtures import FIXTURE_ID, decision_time
from axiom.execution.money import cents
from axiom.execution.state import TERMINAL, OrderStatus, replay
from axiom.routing.broker import CAPABILITY_MATRIX
from axiom.routing.contracts import OrderSheet, OrderType, TenantMode, TimeInForce
from axiom.routing.modes import LIVE_CAPABILITY_ENV, DeploymentControls

if TYPE_CHECKING:
    from axiom.api.llm import LLMBoundary
    from axiom.api.service import FoldmarkService

MARKET_SOURCE = f"fixture:{FIXTURE_ID}"
COST_SOURCE = "cost-config:practice-fixture"
US_FUND, CA_FUND = "syn:us-broad", "syn:ca-broad"
FLOW_OF = {
    "WHAT_CHANGED": "WHAT_CHANGED", "CASH_IDEAS": "CASH_IDEAS", "DRAFT_DRIFT_RULE": "KEEP_MIX",
    "PRACTICE_RUN": "PRACTICE_RUN", "WHY_NO_TRADE": "WHY_NO_TRADE",
    "APPROVE_TRADE": "APPROVE_TRADE", "PAUSE": "PAUSE",
}
# Flows whose answers are always the deterministic text: status, confirmations and pause.
CRITICAL_FLOWS = frozenset({"PAUSE", "APPROVE_TRADE", "PRACTICE_RUN", "KEEP_MIX"})

# -- the tool allowlist ------------------------------------------------------------------------
READ, DRAFT, AUDIT = "READ", "DRAFT", "AUDIT"
ALLOWED_KINDS = frozenset({READ, DRAFT, AUDIT})
F = TypeVar("F", bound=Callable[..., Any])


@dataclass(frozen=True)
class ToolSpec:
    name: str
    kind: str  # READ (no writes) | DRAFT (saves a draft; no account change) | AUDIT (receipt)
    description: str
    fn: Callable[..., Any]


TOOLS: dict[str, ToolSpec] = {}


def tool(name: str, kind: str, description: str) -> Callable[[F], F]:
    if kind not in ALLOWED_KINDS:
        raise ValueError(f"tool kind {kind!r} is not allowed")

    def deco(fn: F) -> F:
        TOOLS[name] = ToolSpec(name, kind, description, fn)
        return fn

    return deco


def allowlist() -> list[dict[str, str]]:
    return [{"name": t.name, "kind": t.kind, "description": t.description}
            for t in sorted(TOOLS.values(), key=lambda t: t.name)]


class ToolNotAllowed(KeyError):
    pass


class Toolbox:
    """The only way a flow reads engine data: allowlisted tools, each call traced."""

    def __init__(self, svc: FoldmarkService, user: str) -> None:
        self.svc, self.user = svc, user
        self.trace: list[dict[str, Any]] = []

    def call(self, name: str, **args: Any) -> Any:
        spec = TOOLS.get(name)
        if spec is None or spec.kind not in ALLOWED_KINDS:
            raise ToolNotAllowed(name)
        out = spec.fn(self.svc, self.user, **args)
        self.trace.append({"tool": name, "kind": spec.kind,
                           "args": json.loads(json.dumps(args, sort_keys=True, default=str)),
                           "result_sha256": _digest(out)})
        return out


def _past(svc: FoldmarkService, user: str, session: int) -> int:
    """Tools read only sessions at or before the user's Practice clock (no look-ahead)."""
    if not 0 <= session <= svc.clock(user).session:
        raise ValueError(f"session {session} is outside this account's Practice clock")
    return session


def _digest(x: Any) -> str:
    return hashlib.sha256(json.dumps(x, sort_keys=True, default=str).encode()).hexdigest()[:16]


@tool("clock.now", READ, "The Practice clock: session index, date and decision time.")
def t_clock(svc: FoldmarkService, user: str) -> dict[str, Any]:
    c = svc.clock(user)
    return {"session": c.session, "date": c.date, "at": c.at.isoformat(),
            "last_session": c.last_session}


@tool("account.portfolio", READ, "Valuation at point-in-time closes, cash buckets, rules, open "
      "orders, plans and pause state, from the Practice ledger.")
def t_portfolio(svc: FoldmarkService, user: str) -> dict[str, Any]:
    return svc.portfolio(user)


@tool("account.valuation_at", READ, "The account as recorded at an earlier session's decision "
      "time, valued with the prices visible then.")
def t_valuation_at(svc: FoldmarkService, user: str, session: int) -> dict[str, Any]:
    at = decision_time(svc.engine.market.session_dates[_past(svc, user, session)])
    evs = [e for e in svc._events(user) if datetime.fromisoformat(e["occurred_at"]) <= at]
    if not evs:
        return {"as_of": at.isoformat(), "valuation": None, "positions": {}, "account_version": 0}
    st = replay(ACCOUNT, user, evs[0]["mode"], evs)
    return {"as_of": at.isoformat(), "valuation": svc.engine.valuation(st, at),
            "positions": dict(st.positions), "account_version": st.version}


@tool("ledger.window", READ, "Ledger events recorded after one session's decision time, up to "
      "another's.")
def t_window(svc: FoldmarkService, user: str, after_session: int,
             until_session: int) -> list[dict[str, Any]]:
    days = svc.engine.market.session_dates
    lo = decision_time(days[_past(svc, user, after_session)])
    hi = decision_time(days[_past(svc, user, until_session)])
    return [{"seq": e["seq"], "kind": e["kind"], "at": e["occurred_at"], "payload": e["payload"]}
            for e in svc._events(user) if lo < datetime.fromisoformat(e["occurred_at"]) <= hi]


@tool("market.closes", READ, "Latest closing prices and USD/CAD visible at a session's decision "
      "time (synthetic fixture).")
def t_closes(svc: FoldmarkService, user: str, session: int,
             instruments: list[str]) -> dict[str, Any]:
    at = decision_time(svc.engine.market.session_dates[_past(svc, user, session)])
    prices: dict[str, Any] = {}
    for iid in instruments:
        bar, age = svc.engine.quote(iid, at)
        ins = svc.engine.market.instruments.get(iid)
        prices[iid] = None if bar is None or ins is None else {
            "close": str(bar.close), "date": bar.session_date.isoformat(), "age_sessions": age,
            "currency": ins.currency.value}
    rate, fx_age = svc.engine.fx_rate(at)
    return {"at": at.isoformat(), "prices": prices,
            "usdcad": None if rate is None else {"rate": str(rate), "age_sessions": fx_age}}


@tool("rules.constraints", READ, "Active rules and their limits, the execution-policy version "
      "and limits, and the model allowlist.")
def t_constraints(svc: FoldmarkService, user: str) -> dict[str, Any]:
    st = svc._state(user)
    rules = [{"rule_id": rid, "version": r["version"], "status": r["status"],
              "approval": r.get("approval"), "expires_at": r.get("expires_at"),
              "params": r["params"]} for rid, r in sorted(st.rules.items())]
    lim = svc.engine.limits
    return {"mode": st.mode, "paused": st.paused, "rules": rules,
            "policy": {"version": pol.POLICY_VERSION,
                       "max_quote_age_sessions": lim.max_quote_age_sessions,
                       "max_fx_age_sessions": lim.max_fx_age_sessions},
            "model_allowlist": {k: sorted(v) for k, v in pol.MODEL_ALLOWLIST.items()},
            "data_evidence": svc.engine.evidence}


@tool("scan.candidates", READ, "Per-instrument coverage and after-cost candidates from the "
      "illustrative fixture-momentum-v1 model.")
def t_scan(svc: FoldmarkService, user: str) -> dict[str, Any]:
    return svc.scan(user)


@tool("forecast.records", READ, "Stored forecast distributions for a session and horizon.")
def t_forecasts(svc: FoldmarkService, user: str, session: int,
                horizon: int) -> dict[str, dict[str, Any]]:
    svc.ensure_market(_past(svc, user, session))
    return {r["instrument_id"]: r for r in svc.forecasts.forecasts(session=session)
            if r["horizon_sessions"] == horizon}


@tool("costs.estimate", READ, "Estimated one-way buy cost for an amount of CAD cash, from the "
      "Practice cost configuration (spread, slippage, FX fee).")
def t_costs(svc: FoldmarkService, user: str, instrument_id: str,
            amount_cad: str) -> dict[str, str]:
    eng = svc.engine
    ins = eng.market.instruments[instrument_id]
    side = eng.costs.side_cost_bps(ins.asset_class) * BPS
    fx = ins.currency.value != "CAD"
    amt = Decimal(amount_cad)
    fee = eng.costs.fx_fee(amt) if fx and amt > 0 else Decimal("0.00")
    return {"spread_and_slippage_rate": str(side), "fx_fee_rate": str(eng.costs.fx_fee_rate if fx else 0),
            "fx_min_fee_cad": str(eng.costs.fx_min_fee_cad if fx else 0), "amount_cad": str(amt),
            "est_cost_cad": str(cents(amt * side + fee))}


@tool("decisions.list", READ, "Recorded rule decisions, newest first, with their current status.")
def t_decisions(svc: FoldmarkService, user: str) -> list[dict[str, Any]]:
    out = []
    for e in reversed(svc._events(user)):
        if e["kind"] == "DECISION_RECORDED":
            p = e["payload"]
            out.append(p | {"status": svc._proposal_status(user, p)})
            if len(out) >= 50:
                break
    return out


@tool("decision.detail", READ, "One decision record with its policy checks and what was executed.")
def t_decision(svc: FoldmarkService, user: str, decision_id: str) -> dict[str, Any]:
    return svc.explain(user, decision_id)


@tool("orders.open", READ, "Pause state, active rules, open simulated orders, active plans and "
      "pending settlements.")
def t_open(svc: FoldmarkService, user: str) -> dict[str, Any]:
    return pause_facts(svc, user)


@tool("controls.state", READ, "Pause state, autoplay, and each live-trading gate with whether it "
      "is open.")
def t_controls(svc: FoldmarkService, user: str) -> dict[str, Any]:
    return {"paused": svc._state(user).paused, "mode": "PRACTICE",
            "autoplay": svc.autoplay_status(user), "live_gates": live_gates()}


@tool("calendar.next_sessions", READ, "The next trading sessions in the fixture calendar, with "
      "their decision times.")
def t_next_sessions(svc: FoldmarkService, user: str, n: int) -> list[dict[str, Any]]:
    c = svc.clock(user)
    days = svc.engine.market.session_dates
    return [{"session": i, "date": days[i].isoformat(), "decision_at": decision_time(days[i]).isoformat()}
            for i in range(c.session + 1, min(c.session + n, c.last_session) + 1)]


@tool("draft.mix_rule", DRAFT, "Save a versioned drift-rule draft for the two sample funds. "
      "Changes nothing until the user confirms it.")
def t_draft_rule(svc: FoldmarkService, user: str, **params: Any) -> dict[str, Any]:
    return svc.draft_rule(user, params)


@tool("draft.practice_run", DRAFT, "Save a draft Practice run of an approved rule over the next "
      "sessions. Runs nothing until the user confirms it.")
def t_draft_run(svc: FoldmarkService, user: str, rule_id: str, rule_version: int,
                sessions: int, schedule: list[dict[str, Any]]) -> dict[str, Any]:
    c = svc.clock(user)
    run_id = svc.store.save_run(user, rule_id, rule_version, c.session, sessions, schedule)
    return {"run_id": run_id, "rule_id": rule_id, "rule_version": rule_version,
            "start_session": c.session, "sessions": sessions, "schedule": schedule}


@tool("receipt.record", AUDIT, "Append an immutable, content-addressed receipt of what was shown.")
def t_receipt(svc: FoldmarkService, user: str, kind: str, body: dict[str, Any]) -> str:
    return svc.store.record_receipt(user, kind, body)


# -- shared facts ------------------------------------------------------------------------------
def live_gates() -> list[dict[str, Any]]:
    """Each independent gate a live order would need (axiom.routing). None can be opened from chat,
    and this service has no live accounts, operator authorizations or broker connections."""
    dep = DeploymentControls.from_env(os.environ)
    read_only = sorted(k for k in CAPABILITY_MATRIX if k != "foldmark-paper")
    return [
        {"gate": "deployment_capability", "label": "live-order capability on this deployment",
         "open": dep.live_order_capability,
         "detail": f"{LIVE_CAPABILITY_ENV} is {'enabled' if dep.live_order_capability else 'off'}"},
        {"gate": "operator_authorization", "label": "a signed operator authorization for your account",
         "open": False, "detail": "none is registered: this service has no live accounts"},
        {"gate": "account_mode", "label": "account mode LIVE_APPROVE", "open": False,
         "detail": "your account is in PRACTICE mode"},
        {"gate": "broker_trade_scope", "label": "a broker connection with trade scope", "open": False,
         "detail": "no broker is connected; the listed connectors are read-only: "
                   + ", ".join(read_only)},
        {"gate": "per_order_approval", "label": "your approval of the exact order after a fresh sign-in",
         "open": False, "detail": "possible only after the gates above"},
    ]


def pause_facts(svc: FoldmarkService, user: str) -> dict[str, Any]:
    """What pausing covers, what stays open and what can still fill (from the Practice ledger)."""
    st = svc._state(user)
    rules = [{"rule_id": rid, "version": int(r["version"]), "approval": r.get("approval")}
             for rid, r in sorted(st.rules.items()) if r["status"] == "ACTIVE"]
    orders = [svc._order_view(o) for o in sorted(st.orders.values(), key=lambda o: o.submitted_at)
              if OrderStatus(o.status) not in TERMINAL]
    plans = [{"plan_id": pid, "status": svc.engine.plan_status(st, pid),
              "decision_id": p["decision_id"]} for pid, p in sorted(st.plans.items())
             if p["status"] == "ACTIVE"]
    scopes = [{"scope": "account", "id": ACCOUNT, "effect": "no new simulated orders are submitted"}]
    scopes += [{"scope": "rule", "id": f"{r['rule_id']} v{r['version']}",
                "effect": "not checked by the daily job while paused"} for r in rules]
    scopes += [{"scope": "plan", "id": p["plan_id"], "effect": "legs not yet sent wait until resume"}
               for p in plans]
    return {"paused": st.paused, "scopes": scopes, "rules": rules, "open_orders": orders,
            "plans": plans,
            "can_still_fill": [] if st.paused else [o["order_id"] for o in orders],
            "when_paused": ("open orders do not fill: the engine stops each one at its next "
                            "simulated execution (reason PAUSED); fills already recorded stand"),
            "settlements": [dict(s) for s in st.settlements],
            "settlements_note": "sales that already filled still settle while paused",
            "autoplay": svc.autoplay_status(user), "mode": "PRACTICE", "source": LEDGER_SOURCE}


def _model_version(model_id: str) -> str:
    m = re.search(r"-v(\d+)$", model_id)
    return m.group(1) if m else "unversioned"


def practice_order_sheet(user: str, rec: dict[str, Any]) -> OrderSheet:
    """The exact first leg of a Practice rebalance proposal as an order sheet. Its digest binds an
    approval to exactly what was shown; the follow-on buy is sized from settled proceeds."""
    sell = rec["plan"]["sell"]
    return OrderSheet(
        tenant=user, account=ACCOUNT, mode=TenantMode.PRACTICE, instrument_id=sell["instrument_id"],
        side="SELL", quantity=Decimal(sell["quantity"]), order_type=OrderType.MARKET,
        limit_price=None, time_in_force=TimeInForce.DAY, currency=sell["currency"],
        expires_at=datetime.fromisoformat(rec["proposal_expires_at"]), model_id=rec["model_id"],
        model_version=_model_version(rec["model_id"]), policy_version=pol.POLICY_VERSION,
        data_snapshot=f"{FIXTURE_ID}@{rec['as_of']}",
        account_snapshot_version=int(rec["account_version"]), proposal_id=rec["decision_id"],
        reference_price=Decimal(sell["ref_price"]), rule_id=rec["rule_id"],
        rule_version=int(rec["rule_version"]), leg=0)


# -- flows ---------------------------------------------------------------------------------------
@dataclass
class Ctx:
    svc: FoldmarkService
    user: str
    intent: chat.Intent
    tb: Toolbox
    cz: Claims
    clock: dict[str, Any]


@dataclass
class Answer:
    flow: str | None
    text: str
    facts: dict[str, Any]
    actions: list[dict[str, Any]] = field(default_factory=list)
    receipts: list[str] = field(default_factory=list)


def control(kind: str, label: str, method: str, path: str, body: dict[str, Any] | None = None,
            *, note: str = "", primary: bool = True) -> dict[str, Any]:
    """A control the client may show. Pressing it is the user's explicit action; the server then
    validates the command again (nothing here executes it)."""
    return {"kind": kind, "label": label, "method": method, "path": path, "body": body or {},
            "note": note, "primary": primary, "requires_user_action": True}


def _name(x: Ctx, iid: str) -> str:
    ins = x.svc.engine.market.instruments.get(iid)
    return ins.name if ins else iid


def _vref(pf: dict[str, Any]) -> str:
    return f"account-v{pf['account_version']}@{pf['valuation']['as_of']}"


def _pct_dp(frac: Decimal | str) -> int:
    return 0 if (Decimal(frac) * 100) == (Decimal(frac) * 100).to_integral_value() else 2


def _exposure(x: Ctx, v: dict[str, Any], ref: str) -> str:
    total = Decimal(v["total_cad"])
    if total <= 0:
        return "There is nothing to measure exposure on yet."
    parts, usd, cash = [], Decimal(0), Decimal(0)
    for p in v["positions"]:
        n = _name(x, p["instrument_id"])
        parts.append(f"{n} {x.cz.pct(f'{n} weight', p['weight'], 'valuation', ref)}")
        if p["currency"] == "USD":
            usd += Decimal(p["value_cad"])
    for ccy, b in v["cash"].items():
        cash += Decimal(b["value_cad"])
        if ccy == "USD":
            usd += Decimal(b["value_cad"])
    if cash:
        parts.append(f"cash {x.cz.pct('Cash weight', cash / total, 'valuation', ref)}")
    usd_d = x.cz.pct("Share of the portfolio in US dollars", usd / total, "valuation", ref)
    return f"Exposure: {', '.join(parts)}; {usd_d} of the portfolio is in US dollars."


def _data_age(x: Ctx, v: dict[str, Any], ref: str) -> str:
    pos = v["positions"]
    if not pos:
        return "No prices were needed: there are no holdings."
    latest = max(p["price_date"] for p in pos)
    oldest = max(int(p["age_sessions"] or 0) for p in pos)
    d = x.cz.date("Date of the latest closing prices used", latest, "valuation", ref,
                  source=MARKET_SOURCE, evidence="SYNTHETIC")
    a = x.cz.num("Age of the oldest price used, in sessions", oldest, "sessions", "valuation", ref,
                 source=MARKET_SOURCE, evidence="SYNTHETIC")
    return (f"Prices are closes dated {d} ({a} sessions old at your Practice clock) from the "
            f"synthetic fixture {FIXTURE_ID}.")


def f_what_changed(x: Ctx) -> Answer:
    s, cz, tb = x.clock["session"], x.cz, x.tb
    days = x.svc.engine.market.session_dates
    pf = tb.call("account.portfolio")
    v1, ref1 = pf["valuation"], _vref(pf)
    total1 = Decimal(v1["total_cad"])
    now_d = cz.money("Portfolio value now", total1, "CAD", "valuation", ref1)
    expo, age = _exposure(x, v1, ref1), _data_age(x, v1, ref1)
    if s == 0:
        today = cz.date("Practice clock date", x.clock["date"], "calendar", f"session-{s}",
                        source=MARKET_SOURCE, evidence="SYNTHETIC")
        text = (f"Your Practice clock is at its first session ({today}), so there is no earlier "
                f"session to compare with. Your portfolio is {now_d}. {expo} {age}")
        return Answer("WHAT_CHANGED", text, {"from": None, "to": v1, "drivers": [], "events": []})
    prev = tb.call("account.valuation_at", session=s - 1)
    v0, ref0 = prev["valuation"], f"account-v{prev['account_version']}@{prev['as_of']}"
    held0 = {iid: Decimal(q) for iid, q in prev["positions"].items() if Decimal(q) != 0}
    ids = sorted(set(held0) | {p["instrument_id"] for p in v1["positions"]})
    m1 = tb.call("market.closes", session=s, instruments=ids)
    m0 = tb.call("market.closes", session=s - 1, instruments=ids)
    fx1 = Decimal(m1["usdcad"]["rate"]) if m1["usdcad"] else None
    fx0 = Decimal(m0["usdcad"]["rate"]) if m0["usdcad"] else None
    drivers: list[dict[str, Any]] = []
    price_total, fx_total = Decimal(0), Decimal(0)
    for iid, q0 in sorted(held0.items()):
        p1, p0 = m1["prices"].get(iid), m0["prices"].get(iid)
        if not p1 or not p0:
            continue
        usd = p1["currency"] == "USD"
        f1, f0 = (fx1, fx0) if usd else (Decimal(1), Decimal(1))
        if f1 is None or f0 is None:
            continue
        c1, c0 = Decimal(p1["close"]), Decimal(p0["close"])
        pe, fe = q0 * (c1 - c0) * f1, q0 * c0 * (f1 - f0)
        price_total += pe
        fx_total += fe
        drivers.append({"instrument_id": iid, "units": str(q0), "close_from": str(c0),
                        "close_to": str(c1), "date_from": p0["date"], "date_to": p1["date"],
                        "return": f"{c1 / c0 - 1:.6f}", "price_effect_cad": f"{pe:.2f}",
                        "fx_effect_cad": f"{fe:.2f}"})
    if v0 and "USD" in v0["cash"] and fx1 is not None and fx0 is not None:
        b = v0["cash"]["USD"]
        fx_total += (Decimal(b["available"]) + Decimal(b["reserved"]) + Decimal(b["unsettled"])) * (fx1 - fx0)
    total0 = Decimal(v0["total_cad"]) if v0 else Decimal(0)
    delta = total1 - total0
    other = delta - price_total - fx_total
    win = tb.call("ledger.window", after_session=s - 1, until_session=s)
    fills = [e for e in win if e["kind"] == "FILL"]
    wref = f"ledger-seq-{win[0]['seq']}..{win[-1]['seq']}" if win else "ledger-window-empty"
    d0 = cz.date("Previous session", days[s - 1].isoformat(), "calendar", f"session-{s - 1}",
                 source=MARKET_SOURCE, evidence="SYNTHETIC")
    moved = [d for d in drivers if Decimal(d["price_effect_cad"]) != 0]
    if delta == 0 and not moved and fx_total.quantize(Decimal("0.01")) == 0:
        parts = [f"Nothing changed since the previous session ({d0}): your Practice portfolio is "
                 f"still {now_d}, and the closing prices of your holdings did not move."]
    else:
        dd = cz.money("Change in portfolio value since the previous session", delta, "CAD",
                      "valuation", f"{ref0} -> {ref1}", signed=True)
        parts = [f"Since the previous session ({d0}), your Practice portfolio moved {dd} to "
                 f"{now_d}."]
    for d in sorted(moved, key=lambda d: abs(Decimal(d["price_effect_cad"])), reverse=True)[:2]:
        n = _name(x, d["instrument_id"])
        r = cz.pct(f"{n} close-to-close return", d["return"], "price",
                   f"{d['instrument_id']}@{d['date_to']}", unit="return", dp=2, signed=True,
                   source=MARKET_SOURCE, evidence="SYNTHETIC")
        e = cz.money(f"Effect of the {n} price move on your units", d["price_effect_cad"], "CAD",
                     "valuation", ref1, signed=True)
        u = cz.num(f"{n} units held at the previous session", d["units"], "units", "valuation", ref0)
        parts.append(f"{n} closed {r}, worth {e} on your {u} units.")
    if fx1 is not None and fx0 is not None and fx_total.quantize(Decimal("0.01")) != 0:
        fr = cz.pct("USD/CAD change", fx1 / fx0 - 1, "fx", f"USDCAD@{x.clock['date']}",
                    unit="return", dp=2, signed=True, source=MARKET_SOURCE, evidence="SYNTHETIC")
        fe_d = cz.money("Effect of the USD/CAD move on your US-dollar holdings", fx_total, "CAD",
                        "valuation", ref1, signed=True)
        parts.append(f"USD/CAD moved {fr}, worth {fe_d} on your US-dollar holdings.")
    if abs(other) >= Decimal("0.01"):
        o = cz.money("Simulated trades, costs and rounding in this window", other, "CAD", "ledger",
                     wref, signed=True)
        nf = (f" ({cz.num('Simulated fills in this window', len(fills), 'count', 'ledger', wref)}"
              " simulated fills)") if fills else ""
        parts.append(f"Simulated trades, costs and rounding account for {o}{nf}.")
    parts += [expo, age]
    facts = {"from": {"as_of": prev["as_of"], "valuation": v0}, "to": v1,
             "change_cad": f"{delta:.2f}", "drivers": drivers,
             "fx": {"from": str(fx0) if fx0 else None, "to": str(fx1) if fx1 else None,
                    "effect_cad": f"{fx_total:.2f}"},
             "other_cad": f"{other:.2f}",
             "events": [{"seq": e["seq"], "kind": e["kind"], "at": e["at"]} for e in win]}
    return Answer("WHAT_CHANGED", " ".join(parts), facts)


def f_cash(x: Ctx) -> Answer:
    cz, tb, s = x.cz, x.tb, x.clock["session"]
    pf = tb.call("account.portfolio")
    v, ref = pf["valuation"], _vref(pf)
    fx = Decimal(v["fx_usdcad"]) if v["fx_usdcad"] else None
    avail = reserved = unsettled = Decimal(0)
    for ccy, b in v["cash"].items():
        f = Decimal(1) if ccy == "CAD" else (fx or Decimal(0))
        avail += Decimal(b["available"]) * f
        reserved += Decimal(b["reserved"]) * f
        unsettled += Decimal(b["unsettled"]) * f
    cons = tb.call("rules.constraints")
    sc = tb.call("scan.candidates")
    h = decisions.MOMENTUM_WINDOW
    fcs = tb.call("forecast.records", session=s, horizon=h)
    rows = [r for r in sc["instruments"] if "expected_net_20" in r]
    cands = sorted([r for r in rows if r["status"] == "CANDIDATE"],
                   key=lambda r: Decimal(r["expected_net_20"]), reverse=True)
    near = sorted([r for r in rows if r["status"] == "ABSTAIN"],
                  key=lambda r: Decimal(r["expected_net_20"]), reverse=True)[:2]
    has_cash = avail >= Decimal("1.00")
    mref = f"{sc['model_id']}@{sc['as_of']}"
    base = {"flow": "CASH_IDEAS", "as_of": x.clock["at"], "session": s, "mode": "PRACTICE",
            "cash_cad_equivalent": {"available": f"{avail:.2f}", "reserved": f"{reserved:.2f}",
                                    "unsettled": f"{unsettled:.2f}"},
            "constraints": {"policy_version": cons["policy"]["version"],
                            "active_rules": [r["rule_id"] for r in cons["rules"]
                                             if r["status"] == "ACTIVE"],
                            "buy_consent": "none: no approved rule buys with free cash"},
            "evidence": "SYNTHETIC", "source": MARKET_SOURCE}
    options: list[dict[str, Any]] = []
    for r in cands + near:
        iid = r["instrument_id"]
        f = fcs.get(iid)
        cost = tb.call("costs.estimate", instrument_id=iid, amount_cad=f"{avail:.2f}" if has_cash else "0")
        options.append({
            "action": "BUY", "instrument_id": iid, "scan_status": r["status"], "scan_reasons": r["reasons"],
            "signal": {"model_id": sc["model_id"], "horizon_sessions": h,
                       "expected_gross": r["expected_gross_20"],
                       "est_round_trip_cost": r["est_round_trip_cost"],
                       "expected_net": r["expected_net_20"]},
            "uncertainty": None if f is None else {
                "forecast_id": f["forecast_id"], "model_id": fc.MODEL_ID,
                "model_version": str(fc.MODEL_VERSION), "horizon_sessions": h,
                "q10": f["quantiles"]["0.10"], "q90": f["quantiles"]["0.90"],
                "sd": f["distribution"]["sd"]},
            "cost": cost,
            "feasible": has_cash, "blocked_by": [] if has_cash else ["INSUFFICIENT_SETTLED_CASH"],
            "requires": "a rule you approve; nothing is bought from this answer"})
    hold: dict[str, Any] = {"action": "HOLD", "instrument_id": None, "expected_return": "0",
            "cost": {"est_cost_cad": "0.00"}, "feasible": True, "blocked_by": [],
            "note": "cash earns no interest in this Practice fixture"}
    winners = [o for o in options if o["scan_status"] == "CANDIDATE" and has_cash]
    ranked = winners + [hold] + [o for o in options if o not in winners]
    receipts: list[str] = []
    table = []
    for i, o in enumerate(ranked, start=1):
        rid = tb.call("receipt.record", kind="cash-option", body=base | {"rank": i, "option": o})
        receipts.append(rid)
        table.append({"rank": i, "action": o["action"], "instrument_id": o["instrument_id"],
                      "receipt_id": rid})
    decision_rid = tb.call("receipt.record", kind="cash-decision",
                           body=base | {"ranking": table, "chosen": table[0]})
    receipts.append(decision_rid)

    av = cz.money("Settled cash available (CAD equivalent)", avail, "CAD", "valuation", ref)
    rs = cz.money("Cash reserved for open orders (CAD equivalent)", reserved, "CAD", "valuation", ref)
    us = cz.money("Cash from sales not yet settled (CAD equivalent)", unsettled, "CAD", "valuation", ref)
    parts = [f"You have {av} of settled cash available ({rs} reserved for open orders, {us} not "
             "yet settled)."]
    if not has_cash:
        parts.append("With no settled cash, my decision is to hold: there is nothing to invest.")
    elif winners:
        parts.append(f"My ranking puts {_name(x, winners[0]['instrument_id'])} first, ahead of "
                     "holding cash.")
    else:
        parts.append("My decision is to hold: no instrument clears its costs by the model's minimum.")
    top = cands[0] if cands else None
    if top is not None:
        n = _name(x, top["instrument_id"])
        net = cz.pct(f"{n} expected return over the horizon after costs", top["expected_net_20"],
                     "model", mref, unit="return", dp=2, signed=True,
                     source=f"model:{sc['model_id']}", evidence="MODEL")
        hd = cz.num("Forecast horizon", h, "sessions", "model", sc["model_id"],
                    source=f"model:{sc['model_id']}", evidence="MODEL")
        co = cz.pct(f"{n} estimated round-trip cost", top["est_round_trip_cost"], "model", mref,
                    unit="cost", dp=2, source=COST_SOURCE, evidence="CONFIG")
        lead = "If cash were available, the" if not has_cash else "The"
        sent = (f"{lead} illustrative model ranks {n} first: {net} expected over {hd} sessions "
                f"after an estimated {co} round-trip cost")
        f = fcs.get(top["instrument_id"])
        if f is not None:
            fsrc = f"forecast-store:{fc.MODEL_ID}-v{fc.MODEL_VERSION}"
            lvl = cz.add("Probability the outcome falls inside the range", "0.80", "probability",
                         "80%", "forecast", f["forecast_id"], source=fsrc, evidence="MODEL")
            q10 = cz.pct(f"{n} return, 10th percentile", f["quantiles"]["0.10"], "forecast",
                         f["forecast_id"], unit="return", dp=2, signed=True, source=fsrc,
                         evidence="MODEL")
            q90 = cz.pct(f"{n} return, 90th percentile", f["quantiles"]["0.90"], "forecast",
                         f["forecast_id"], unit="return", dp=2, signed=True, source=fsrc,
                         evidence="MODEL")
            fid = cz.ident("Forecast record", f["forecast_id"], "forecast", source=fsrc,
                           evidence="MODEL")
            sent += f", with an {lvl} range of {q10} to {q90} (forecast {fid})"
        parts.append(sent + ".")
    else:
        parts.append("No instrument clears the model's minimum edge after costs.")
    zero = cz.pct("Expected return of holding cash", "0", "config", "practice-cash", unit="return",
                  dp=2, source="fixture-config:no-cash-interest", evidence="CONFIG")
    parts.append(f"Holding cash is the alternative: {zero} expected, with no cost.")
    parts.append("Nothing is bought without a rule you approve, and the model is a synthetic-fixture "
                 "illustration, not validated.")
    facts = {"cash_cad_equivalent": base["cash_cad_equivalent"], "constraints": base["constraints"],
             "ranking": table, "options": ranked, "decision_receipt_id": decision_rid,
             "model_note": sc["model_note"], "horizon_sessions": h}
    actions = [control("OPEN_RECEIPT", "Open the decision receipt", "GET",
                       f"/v1/receipts/{decision_rid}", primary=False)]
    return Answer("CASH_IDEAS", " ".join(parts), facts, actions, receipts)


def _validation_answer(x: Ctx, problems: list[str]) -> Answer:
    text = "I could not draft that rule: " + "; ".join(problems) + "."
    for m in NUM_RE.finditer(text):
        x.cz.add("A limit of the rule check, or a number from your message", m.group(0), "percent",
                 m.group(0), "validator", "chat.mix_intent", source="validator:drift-rule-draft",
                 evidence="CONFIG")
    return Answer("KEEP_MIX", text, {"problems": problems, "requires_confirmation": False})


def f_keep_mix(x: Ctx) -> Answer:
    it, cz, tb = x.intent, x.cz, x.tb
    if it.problems:
        return _validation_answer(x, it.problems)
    prm = dict(it.params)
    target_from = "your message"
    if prm.get("use_current_mix"):
        pf = tb.call("account.portfolio")
        us = next((p for p in pf["valuation"]["positions"] if p["instrument_id"] == US_FUND), None)
        w = (Decimal(us["weight"]) if us else Decimal(0)).quantize(Decimal("0.01"))
        mi = chat.mix_intent(w * 100, None, band_points=Decimal(prm["band"]) * 100)
        if mi.problems:
            return _validation_answer(x, mi.problems)
        prm = dict(mi.params) | {"band_from": prm.get("band_from", "default")}
        target_from = "your current mix, rounded to a whole percent"
    d = tb.call("draft.mix_rule", target_weight=prm["target_weight"], upper_band=prm["upper_band"],
                ca_weight=prm.get("ca_weight"), band_from=prm.get("band_from", "your message"),
                target_from=target_from)
    dr, did = d["draft"], d["draft_id"]
    src = f"draft:{did}"
    target, upper = Decimal(prm["target_weight"]), Decimal(prm["upper_band"])
    ver = cz.num("Rule version this draft would create", dr["version"], "version", "draft", did,
                 source=src, evidence="CONFIG")
    tgt = cz.pct("Target weight for the Sample US ETF", target, "draft", did, dp=_pct_dp(target),
                 source=src, evidence="CONFIG")
    up = cz.pct("Trigger: rebalance when the US fund is above", upper, "draft", did,
                dp=_pct_dp(upper), source=src, evidence="CONFIG")
    lim = cz.money("Largest simulated order the rule may place", dr["params"]["max_order_value"],
                   "CAD", "draft", did, source=src, evidence="CONFIG")
    days = cz.num("Review period after you confirm", dr["expires_after_days"], "days", "draft", did,
                  suffix="days", source=src, evidence="CONFIG")
    ca = prm.get("ca_weight")
    ca_txt = ""
    if ca:
        cad = cz.pct("Target weight for the Sample Canadian ETF", ca, "draft", did,
                     dp=_pct_dp(ca), source=src, evidence="CONFIG")
        ca_txt = f" and the Sample Canadian ETF near {cad}"
    cur_txt = " (your current mix, rounded)" if target_from.startswith("your current") else ""
    band_txt = ""
    if prm.get("band_from") == "default":
        pts = cz.num("Drift band above the target, in percentage points (default)",
                     f"{(upper - target) * 100:.0f}", "points", "draft", did, source=src,
                     evidence="CONFIG")
        band_txt = (f" The trigger sits {pts} percentage points above the target, the default band;"
                    " ask for a different band to change it.")
    text = (f"Draft rule {DRIFT_RULE_ID}, version {ver}: keep the Sample US ETF near {tgt} of your "
            f"portfolio{ca_txt}{cur_txt}. Trigger: at each daily check, if the US fund is above "
            f"{up}, sell enough of it to return to {tgt} and buy the Sample Canadian ETF with the "
            "settled proceeds. It does not act when the US fund is below its target: this rule only "
            f"trims the US fund.{band_txt} Mode: Practice, simulated money. Limit: {lim} per order. "
            f"Review after {days}. Nothing changes until you confirm.")
    facts = d | {"typed": dr["typed"]}
    actions = [control("CONFIRM_RULE", "Review and confirm this rule", "POST", "/v1/rules/consent",
                       {"draft_id": did, "confirm": True},
                       note="You choose review-first or automatic Practice before confirming.")]
    return Answer("KEEP_MIX", text, facts, actions)


def f_practice_run(x: Ctx) -> Answer:
    cz, tb = x.cz, x.tb
    pf = tb.call("account.portfolio")
    cons = tb.call("rules.constraints")
    active = [r for r in cons["rules"] if r["status"] == "ACTIVE"]
    if not active:
        return Answer("PRACTICE_RUN", "There is no approved rule to run yet. Ask me to keep your "
                      "portfolio close to a mix, review the draft, and confirm it first.",
                      {"rule": None, "mode": "PRACTICE"})
    if pf["paused"]:
        return Answer("PRACTICE_RUN", "Your Practice account is paused, so a run would not check "
                      "any rule. Resume it first, then ask again.",
                      {"rule": active[0], "mode": "PRACTICE", "paused": True},
                      [control("RESUME", "Resume", "POST", "/v1/account/resume")])
    rule = active[0]
    requested = int(x.intent.params.get("sessions", chat.WEEK_SESSIONS))
    sched = tb.call("calendar.next_sessions", n=max(1, min(requested, 10)))
    if not sched:
        return Answer("PRACTICE_RUN", "The synthetic market has no sessions left to run.",
                      {"rule": rule, "mode": "PRACTICE", "schedule": []})
    run = tb.call("draft.practice_run", rule_id=rule["rule_id"], rule_version=int(rule["version"]),
                  sessions=len(sched), schedule=sched)
    rid = run["run_id"]
    src = f"practice-run-draft:{rid}"
    ver = cz.num("Rule version that would run", rule["version"], "version", "rule",
                 f"{rule['rule_id']}-v{rule['version']}", evidence="SIMULATED")
    n = cz.num("Sessions in this run", len(sched), "sessions", "practice-run", rid, source=src,
               evidence="CONFIG")
    d1 = cz.date("First session of the run", sched[0]["date"], "calendar",
                 f"session-{sched[0]['session']}", source=MARKET_SOURCE, evidence="SYNTHETIC")
    d2 = cz.date("Last session of the run", sched[-1]["date"], "calendar",
                 f"session-{sched[-1]['session']}", source=MARKET_SOURCE, evidence="SYNTHETIC")
    review = rule.get("approval") == "REVIEW_FIRST"
    short = (" The synthetic market has no more sessions than that." if len(sched) < requested else "")
    text = (f"Ready to run rule {rule['rule_id']}, version {ver} "
            f"({'review-first' if review else 'automatic'}), in Practice for the next {n} sessions, "
            f"{d1} to {d2}.{short} Each session the engine reads that day's closes and checks the "
            "rule once at the daily decision time; "
            + ("proposals wait for your approval." if review else
               "trades it decides are simulated at the following session's close.")
            + " Simulated money only, and you can pause at any time. Nothing runs until you confirm;"
            " then you get an activity receipt for the run.")
    facts = {"run_id": rid, "rule": rule, "mode": "PRACTICE", "schedule": sched,
             "sessions_requested": requested, "sessions_from": x.intent.params.get("sessions_from"),
             "pause": {"paused": False, "how": "POST /v1/account/pause"}}
    actions = [control("START_PRACTICE_RUN", "Run in Practice", "POST", "/v1/practice/run",
                       {"run_id": rid, "confirm": True}),
               control("PAUSE", "Pause", "POST", "/v1/account/pause", primary=False)]
    return Answer("PRACTICE_RUN", text, facts, actions)


def f_why_no_trade(x: Ctx) -> Answer:
    cz, tb = x.cz, x.tb
    decs = tb.call("decisions.list")
    want = x.intent.params.get("decision_id")
    rec = next((d for d in decs if d["decision_id"] == want), None) if want else (decs[0] if decs else None)
    if rec is None:
        cons = tb.call("rules.constraints")
        if cons["paused"]:
            text = "No rule has been checked while your Practice account is paused."
        elif not [r for r in cons["rules"] if r["status"] == "ACTIVE"]:
            text = ("No trade, because no rule has run: you have no approved rule yet. Ask me to keep "
                    "your portfolio close to a mix to draft one.")
        else:
            text = "No decision has been recorded yet; the next one comes at the next daily check."
        return Answer("WHY_NO_TRADE", text, {"decision_id": None, "paused": cons["paused"]})
    det = tb.call("decision.detail", decision_id=rec["decision_id"])
    r, status, ex = det["record"], det["status"], det["execution"]
    dref = r["decision_id"]
    codes = [c for c, _ in r.get("reasons", [])]
    dd = cz.date("Date of the decision", r["as_of"][:10], "decision", dref)
    pos = r.get("inputs", {}).get("valuation", {}).get("positions", [])
    ages = [{"instrument_id": p["instrument_id"], "price_date": p["price_date"],
             "age_sessions": p["age_sessions"]} for p in pos]
    parts: list[str] = []
    est_costs = (r.get("plan") or {}).get("est_costs_cad")
    w = r.get("observed_weight")
    band = r.get("inputs", {}).get("upper_band")
    if r["action"] == "REBALANCE":
        if status == "EXECUTED":
            orders = ex["orders"]
            ids = ", ".join(f"{cz.ident('Simulated order from this decision', o['order_id'], 'order')}"
                            f" ({o['side'].lower()}, {o['status'].lower()})" for o in orders)
            parts.append(f"It did trade: on {dd} the rule decided to rebalance and placed simulated "
                         f"orders: {ids}.")
        elif status == "AWAITING_APPROVAL":
            exp = cz.date("Proposal expiry date", r["proposal_expires_at"][:10], "decision", dref)
            parts.append(f"Nothing has traded yet: the proposal from {dd} is waiting for your "
                         f"approval until the next session's close ({exp}).")
        elif status == "EXPIRED":
            exp = cz.date("Proposal expiry date", r["proposal_expires_at"][:10], "decision", dref)
            parts.append(f"No trade: the proposal from {dd} expired on {exp} without your approval.")
        else:
            blocks = sorted({c for b in ex["policy_blocks"] for c, _ in b})
            parts.append(f"No trade: the policy check blocked the proposal from {dd} "
                         f"({', '.join(blocks) or 'see the record'}).")
    elif "STALE_QUOTE" in codes:
        cons = tb.call("rules.constraints")
        lim = cz.num("Largest price age the policy accepts, in sessions",
                     cons["policy"]["max_quote_age_sessions"], "sessions", "policy",
                     cons["policy"]["version"], source=f"policy:{cons['policy']['version']}",
                     evidence="CONFIG")
        parts.append(f"No trade: at the check on {dd} the engine abstained because a price was "
                     f"older than {lim} sessions (check STALE_QUOTE).")
    elif "WITHIN_BAND" in codes and w is not None and band is not None:
        wd = cz.pct("Sample US ETF weight at the decision", w, "decision", dref)
        bd = cz.pct("Rule trigger: rebalance above", band, "decision", dref, dp=_pct_dp(band))
        parts.append(f"No trade: at the check on {dd} the Sample US ETF was {wd} of the portfolio, "
                     f"not above the rule's {bd} trigger (check WITHIN_BAND).")
    elif "BELOW_TRADABLE_INCREMENT" in codes and w is not None and band is not None:
        wd = cz.pct("Sample US ETF weight at the decision", w, "decision", dref)
        bd = cz.pct("Rule trigger: rebalance above", band, "decision", dref, dp=_pct_dp(band))
        parts.append(f"No trade: on {dd} the US fund was {wd}, above the {bd} trigger, but the "
                     "excess was smaller than one tradable unit (check BELOW_TRADABLE_INCREMENT).")
    else:
        parts.append(f"No trade: the check on {dd} ended with {r['action']} "
                     f"({', '.join(codes) or 'no reason recorded'}).")
    if ages:
        latest = max(a["price_date"] for a in ages)
        oldest = max(int(a["age_sessions"] or 0) for a in ages)
        pd = cz.date("Date of the closing prices the decision used", latest, "decision", dref,
                     source=MARKET_SOURCE, evidence="SYNTHETIC")
        pa = cz.num("Age of the oldest price at the decision, in sessions", oldest, "sessions",
                    "decision", dref, source=MARKET_SOURCE, evidence="SYNTHETIC")
        parts.append(f"It used closes dated {pd}, at most {pa} sessions old.")
    if est_costs is not None:
        parts.append("Its after-cost estimate was "
                     f"{cz.money('Estimated costs of the proposed rebalance', est_costs, 'CAD', 'decision', dref)}.")
    else:
        parts.append("No trade was sized, so there is no cost estimate.")
    idd = cz.ident("Decision record", dref, "decision")
    ver = cz.num("Rule version used", r["rule_version"], "version", "decision", dref)
    parts.append(f"Evidence: decision {idd}, rule {r['rule_id']} version {ver}, model "
                 f"{r['model_id']}.")
    facts = {"decision_id": dref, "action": r["action"], "status": status, "reasons": r.get("reasons"),
             "observed_weight": w, "upper_band": band, "price_age": ages,
             "est_costs_cad": est_costs, "execution": ex, "as_of": r["as_of"],
             "rule_id": r["rule_id"], "rule_version": r["rule_version"], "model_id": r["model_id"],
             "account_version": r.get("account_version")}
    actions = [control("OPEN_DECISION", "Open the decision record", "GET", f"/v1/decisions/{dref}",
                       primary=False)]
    return Answer("WHY_NO_TRADE", " ".join(parts), facts, actions)


def f_approve(x: Ctx) -> Answer:
    cz, tb = x.cz, x.tb
    ctl = tb.call("controls.state")
    gates = ctl["live_gates"]
    closed = [g for g in gates if not g["open"]]
    parts: list[str] = []
    if x.intent.params.get("live"):
        parts.append("Live trading is not available for your account. A live order needs five "
                     "separate gates, and these are closed: " + "; ".join(g["label"] for g in closed)
                     + ". Chat cannot open any of them.")
    else:
        parts.append("Your account is in Practice mode, so an approval runs with simulated money.")
    decs = tb.call("decisions.list")
    want = x.intent.params.get("decision_id")
    pend = next((d for d in decs if d["status"] == "AWAITING_APPROVAL"
                 and (want is None or d["decision_id"] == want)), None)
    facts: dict[str, Any] = {"mode": "PRACTICE", "live_available": False, "live_gates": gates,
                             "proposal": None}
    actions: list[dict[str, Any]] = []
    if pend is None:
        parts.append("Nothing is waiting for your approval in Practice.")
        if decs:
            last = decs[0]
            ld = cz.date("Date of the latest decision", last["as_of"][:10], "decision",
                         last["decision_id"])
            li = cz.ident("Latest decision record", last["decision_id"], "decision")
            parts.append(f"The latest decision ({li}, {ld}) is {last['status'].replace('_', ' ').lower()}.")
        return Answer("APPROVE_TRADE", " ".join(parts), facts, actions)
    det = tb.call("decision.detail", decision_id=pend["decision_id"])
    rec = det["record"]
    dref = rec["decision_id"]
    sheet = practice_order_sheet(x.user, rec)
    sell, buy, plan = rec["plan"]["sell"], rec["plan"]["buy"], rec["plan"]
    q = cz.num("Units to sell", sell["quantity"], "units", "decision", dref)
    val = cz.money("Estimated value of the sale", sell["est_value_cad"], "CAD", "decision", dref)
    co = cz.money("Estimated costs", plan["est_costs_cad"], "CAD", "decision", dref)
    exp = cz.date("Proposal expiry date", rec["proposal_expires_at"][:10], "decision", dref)
    idd = cz.ident("Proposal (decision record)", dref, "decision")
    parts.append(f"In Practice, the mode your account is approved for, proposal {idd} waits for you: "
                 f"sell {q} units of {_name(x, sell['instrument_id'])} at the next simulated close "
                 f"(about {val}), then buy {_name(x, buy['instrument_id'])} with the settled "
                 f"proceeds. Estimated costs: {co}. It expires at the next session's close ({exp}). "
                 "Approving runs it with simulated money, and the result is read back from the "
                 "Practice ledger.")
    facts["proposal"] = {
        "decision_id": dref, "status": det["status"], "order_sheet": sheet.body(),
        "sheet_digest": sheet.digest, "client_order_id": sheet.client_order_id,
        "follow_on_leg": {"side": "BUY", "instrument_id": buy["instrument_id"],
                          "currency": buy["currency"],
                          "amount": "the settled sale proceeds, converted at the simulated FX rate",
                          "note": "sized at execution; the policy check runs again before it is sent"},
        "est_costs_cad": plan["est_costs_cad"], "est_costs_detail": plan.get("est_costs_detail"),
        "expires_at": rec["proposal_expires_at"], "rule_id": rec["rule_id"],
        "rule_version": rec["rule_version"], "model_id": rec["model_id"],
        "account_version": rec["account_version"], "authoritative_status": "ledger:practice"}
    actions = [control("APPROVE_PRACTICE_PROPOSAL", "Approve in Practice", "POST",
                       f"/v1/proposals/{dref}/approve",
                       {"confirm": True, "sheet_digest": sheet.digest},
                       note="Binds your approval to this exact order sheet."),
               control("OPEN_DECISION", "Open the proposal record", "GET", f"/v1/decisions/{dref}",
                       primary=False)]
    return Answer("APPROVE_TRADE", " ".join(parts), facts, actions)


def f_pause(x: Ctx) -> Answer:
    cz, tb = x.cz, x.tb
    pfx = tb.call("orders.open")
    orders, rules, plans = pfx["open_orders"], pfx["rules"], pfx["plans"]
    rule_txt = "".join(f", including rule {r['rule_id']} version "
                       f"{cz.num('Active rule version', r['version'], 'version', 'rule', r['rule_id'])}"
                       for r in rules)
    if orders:
        ids = ", ".join(cz.ident("Open simulated order", o["order_id"], "order") for o in orders)
        n = cz.num("Open simulated orders", len(orders), "count", "ledger", "open-orders")
        open_txt = f"{n} open simulated order{'' if len(orders) == 1 else 's'} ({ids})"
    else:
        open_txt = ""
    plan_txt = (" Plan steps not yet sent wait until you resume." if plans else "")
    if pfx["paused"]:
        text = ("Your Practice account is paused: no new simulated orders are sent and rules are not "
                "checked. " + (f"Open orders will not fill, {open_txt}: the engine stops each "
                               "one at its next "
                               "simulated execution, and fills already made stand. " if orders else
                               "No orders are open. ")
                + "Sales that already filled still settle." + plan_txt + " Resume when you are ready.")
        actions = [control("RESUME", "Resume", "POST", "/v1/account/resume")]
    else:
        text = (f"Pausing stops new simulated orders for your whole Practice account{rule_txt}. "
                + (f"Until you pause, {open_txt} can still fill; after you pause, open orders "
                   "will not fill: the engine stops each one at its next simulated execution, and "
                   "fills already made stand. " if orders else "You have no open orders. ")
                + "Sales that already filled still settle." + plan_txt
                + " Chat does not pause anything by itself: use the Pause control.")
        actions = [control("PAUSE", "Pause the agent", "POST", "/v1/account/pause")]
    return Answer("PAUSE", text, pfx, actions)


def f_drift(x: Ctx) -> Answer:
    cz, tb = x.cz, x.tb
    pf = tb.call("account.portfolio")
    v, ref = pf["valuation"], _vref(pf)
    seed = tb.call("market.closes", session=0, instruments=[p["instrument_id"] for p in v["positions"]])
    moves = []
    for p in v["positions"]:
        b0 = seed["prices"].get(p["instrument_id"])
        if b0:
            chg = Decimal(p["price"]) / Decimal(b0["close"]) - 1
            moves.append({"instrument_id": p["instrument_id"], "from": b0["close"],
                          "to": p["price"], "change": f"{chg:.6f}"})
    us = next((p for p in v["positions"] if p["instrument_id"] == US_FUND), None)
    w = Decimal(us["weight"]) if us else Decimal(0)
    rule = next((r for r in pf["rules"] if r["rule_id"] == DRIFT_RULE_ID and r["status"] == "ACTIVE"),
                None)
    unchanged = all(abs(Decimal(m["change"])) < Decimal("0.00005") for m in moves)
    why = ("The sample portfolio started with a US-heavy mix; prices have not moved enough to "
           "change it." if unchanged else "Prices moved by different amounts, so weights shifted.")
    wd = cz.pct("Sample US ETF weight", w, "valuation", ref)
    dd = cz.date("Practice clock date", x.clock["date"], "calendar",
                 f"session-{x.clock['session']}", source=MARKET_SOURCE, evidence="SYNTHETIC")
    if rule:
        t = cz.pct("Your rule's target for the US fund", rule["target_weight"], "rule",
                   f"{DRIFT_RULE_ID}-v{rule['version']}", dp=_pct_dp(rule["target_weight"]),
                   evidence="CONFIG")
        tail = f"Your rule targets {t}."
    else:
        tail = ("You have no rebalancing rule yet; you could ask me to draft one, for example "
                "'Keep my portfolio close to this mix'.")
    text = f"Your US fund is {wd} of the portfolio as of {dd}. {why} {tail}"
    return Answer(None, text, {"us_weight": str(w), "price_moves": moves,
                               "target": rule["target_weight"] if rule else None, "valuation": v})


def f_portfolio(x: Ctx) -> Answer:
    cz = x.cz
    pf = x.tb.call("account.portfolio")
    v, ref = pf["valuation"], _vref(pf)
    tot = cz.money("Portfolio value", v["total_cad"], "CAD", "valuation", ref)
    dd = cz.date("Practice clock date", x.clock["date"], "calendar", f"session-{x.clock['session']}",
                 source=MARKET_SOURCE, evidence="SYNTHETIC")
    lines = []
    for p in v["positions"]:
        n = _name(x, p["instrument_id"])
        lines.append(f"{n}: {cz.money(f'{n} value', p['value_cad'], 'CAD', 'valuation', ref)} "
                     f"({cz.pct(f'{n} weight', p['weight'], 'valuation', ref)})")
    for ccy, b in sorted(v["cash"].items()):
        lines.append(f"{ccy} cash: {cz.money(f'{ccy} cash value', b['value_cad'], 'CAD', 'valuation', ref)}")
    text = f"Practice portfolio {tot} as of {dd}. " + "; ".join(lines) + "."
    return Answer(None, text, v)


def f_scan(x: Ctx) -> Answer:
    cz = x.cz
    sc = x.tb.call("scan.candidates")
    k = sc["universe_counts"]
    mref, src = f"{sc['model_id']}@{sc['as_of']}", f"model:{sc['model_id']}"

    def cnt(label: str, key: str) -> str:
        return cz.num(label, k[key], "count", "scan", mref, source=src, evidence="MODEL")

    dd = cz.date("Practice clock date", x.clock["date"], "calendar", f"session-{x.clock['session']}",
                 source=MARKET_SOURCE, evidence="SYNTHETIC")
    cands = [_name(x, r["instrument_id"]) for r in sc["instruments"] if r.get("status") == "CANDIDATE"]
    text = (f"I checked {cnt('Instruments requested', 'requested')} requested instruments as of {dd}: "
            f"{cnt('Instruments with fresh data', 'fresh')} fresh, "
            f"{cnt('Instruments with stale data', 'stale')} stale, "
            f"{cnt('Instruments not in the instrument master', 'unknown')} unknown. Candidates after "
            f"costs: {', '.join(cands) or 'none'}. The model ({sc['model_id']}) is an illustrative "
            "fixture model, not a validated forecast.")
    return Answer(None, text, sc)


def f_goal(x: Ctx) -> Answer:
    cz = x.cz
    start, target = Decimal(x.intent.params["start"]), Decimal(x.intent.params["target"])
    g = chat.goal_arithmetic(start, target)
    kw = {"source": "user-input", "evidence": "USER_INPUT"}
    cz.add("Your starting amount", start, "amount", f"${start:,.0f}", "message", "user-input", **kw)
    cz.add("Your target amount", target, "amount", f"${target:,.0f}", "message", "user-input", **kw)
    ar = {"source": "arithmetic on your numbers", "evidence": "USER_INPUT"}
    cz.add("Multiple needed (target divided by start)", g["multiple"], "multiple",
           g["multiple_display"], "arithmetic", "target/start", **ar)
    cz.add("Gain needed before costs", g["gain_before_costs_pct"], "return", g["gain_display"],
           "arithmetic", "(target/start - 1) x 100", **ar)
    return Answer(None, g["text"], g)


def f_unsupported(x: Ctx, *, llm_on: bool = False) -> Answer:
    text = ("I couldn't match that to something I can do yet. Try one of these." if llm_on else
            "I can't answer that yet. Open-ended questions need an opt-in language provider, which "
            "is not enabled. Try one of these.")
    return Answer(None, text, {"supported": chat.SUPPORTED})


FLOWS: dict[str, Callable[[Ctx], Answer]] = {
    "WHAT_CHANGED": f_what_changed, "CASH_IDEAS": f_cash, "DRAFT_DRIFT_RULE": f_keep_mix,
    "PRACTICE_RUN": f_practice_run, "WHY_NO_TRADE": f_why_no_trade, "APPROVE_TRADE": f_approve,
    "PAUSE": f_pause, "DRIFT_EXPLAIN": f_drift, "PORTFOLIO": f_portfolio, "SCAN": f_scan,
    "GOAL_ARITHMETIC": f_goal,
}


def respond(svc: FoldmarkService, user: str, message: str, llm: LLMBoundary) -> dict[str, Any]:
    """Answer one Ask message. Raises NO_PRACTICE_ACCOUNT before anything else is read."""
    tb = Toolbox(svc, user)
    ck = tb.call("clock.now")
    intent = chat.parse(message)
    intent_by, model = "deterministic parser", None
    if intent.kind == "UNSUPPORTED" and llm.enabled:
        tr = llm.translate(message)
        if tr is not None:
            intent, intent_by, model = tr.intent, "language model, validated", tr.model
    cz = Claims(source=LEDGER_SOURCE, evidence="SIMULATED", as_of=ck["at"])
    x = Ctx(svc, user, intent, tb, cz, ck)
    if intent.kind == "UNSUPPORTED":
        ans = f_unsupported(x, llm_on=llm.enabled)
    else:
        ans = FLOWS[intent.kind](x)
    bad = unsupported(ans.text, cz.items)
    text, phrased_by = ans.text, "deterministic template"
    if (llm.phrasing and ans.flow not in CRITICAL_FLOWS and not intent.problems and cz.items
            and not bad):
        phrased, served = llm.phrase(message, cz.items)
        if phrased is not None:
            text, phrased_by, model = phrased, "language model, by claim marker", served
    written = [t["args"].get("kind") or t["tool"] for t in tb.trace if t["kind"] != READ]
    return {
        "intent": intent.kind, "flow": ans.flow, "answer": text,
        "answer_deterministic": ans.text if text != ans.text else None,
        "claims": cz.to_list(), "facts": ans.facts, "actions": ans.actions,
        "receipts": ans.receipts, "tools": tb.trace,
        "engine": {"intent_by": intent_by, "phrased_by": phrased_by, "model": model,
                   "grounding": "PASS" if not bad else "FAIL", "unsupported_tokens": bad},
        "sources": svc._sources(datetime.fromisoformat(ck["at"])), "limitations": LIMITATIONS,
        "changes_state": False, "records_written": written,
    }
