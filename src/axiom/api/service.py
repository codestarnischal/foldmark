"""Typed Practice service: every operation is scoped to the authenticated user's own account.

The service is the only path from the API to the engine. It never submits to a broker (no broker
adapter exists), and chat output can only create drafts. State changes need an explicit command
with ``confirm=True`` where the product requires a confirmation.

Simulated time: the fixture market covers 2026-01-05..2026-04-07. Each user's Practice account has
a demo clock (a session index). ``advance`` is the calendar-aware job: it moves the clock to the
next session's decision time, processes due simulator events, then evaluates the user's active
rules once for that session.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

from axiom.api import chat
from axiom.api.config import Settings
from axiom.api.store import ProductStore
from axiom.execution import decisions
from axiom.execution.acceptance import FIXTURE_DIR, explain
from axiom.execution.engine import PracticeEngine
from axiom.execution.fixtures import FIXTURE_ID, MarketStream, decision_time
from axiom.execution.ledger import Ledger, LedgerError
from axiom.execution.state import TERMINAL, OrderStatus
from axiom.paths import repo_root

ACCOUNT = "practice"
SAMPLE_POSITIONS = {"syn:us-broad": Decimal("57"), "syn:ca-broad": Decimal("34.4")}
SCAN_UNIVERSE = ["syn:us-broad", "syn:ca-broad", "syn:alpha", "syn:beta", "syn:gamma", "syn:delta",
                 "syn:thin", "syn:omega"]
DRIFT_RULE_ID = "drift-us"
LIMITATIONS = [
    "Simulated money on a synthetic market fixture: prices, volumes and FX are invented.",
    "No forecasting model has passed its preregistered validation; nothing here is advice.",
    "Practice orders never reach a broker.",
]


class ServiceError(Exception):
    def __init__(self, code: str, message: str, status: int = 400, recovery: str = "") -> None:
        super().__init__(message)
        self.code, self.status, self.recovery = code, status, recovery


@dataclass
class Clock:
    session: int
    at: datetime
    date: str
    last_session: int


class FoldmarkService:
    def __init__(self, settings: Settings, fixture_dir: Path | None = None) -> None:
        settings.validate()
        self.settings = settings
        self.store = ProductStore(settings.product_db, code_ttl=settings.code_ttl_seconds,
                                  max_attempts=settings.code_max_attempts,
                                  max_sends_per_hour=settings.code_max_sends_per_hour,
                                  session_ttl=settings.session_ttl_seconds, mailbox=settings.mailbox)
        self.engine = PracticeEngine(Ledger(settings.ledger_db),
                                     MarketStream(fixture_dir or repo_root() / FIXTURE_DIR))

    def close(self) -> None:
        self.engine.ledger.close()
        self.store.close()

    # -- helpers -------------------------------------------------------------------------------
    def _sources(self, at: datetime) -> list[dict[str, str]]:
        return [{"source": FIXTURE_ID, "evidence": "SYNTHETIC", "as_of": at.isoformat(),
                 "note": "fixture prices; bars available 15 minutes after the 16:00 ET close"}]

    def clock(self, user: str) -> Clock:
        idx = self.store.clock_session(user)
        if idx is None:
            raise ServiceError("NO_PRACTICE_ACCOUNT", "start with the sample portfolio first", 409,
                               "POST /v1/practice/sample")
        days = self.engine.market.session_dates
        return Clock(idx, decision_time(days[idx]), days[idx].isoformat(), len(days) - 1)

    def _state(self, user: str):  # type: ignore[no-untyped-def]
        try:
            return self.engine.state(user, ACCOUNT)
        except LedgerError as e:
            raise ServiceError("NO_PRACTICE_ACCOUNT", "start with the sample portfolio first", 409,
                               "POST /v1/practice/sample") from e

    def _events(self, user: str) -> list[dict[str, Any]]:
        return self.engine.ledger.events(user, ACCOUNT)

    # -- auth ----------------------------------------------------------------------------------
    def request_code(self, email: str) -> dict[str, Any]:
        self.store.request_code(email)
        return {"status": "CODE_SENT_IF_ALLOWED",
                "delivery": "local demo mailbox" if self.settings.mailbox == "local" else "none"}

    def verify_code(self, email: str, code: str) -> dict[str, Any]:
        token, user, created = self.store.verify_code(email, code)
        return {"token": token, "user_id": user, "new_user": created,
                "has_practice_account": self.store.clock_session(user) is not None}

    # -- onboarding ----------------------------------------------------------------------------
    def start_sample(self, user: str) -> dict[str, Any]:
        """Open the Practice account with the sample CAD 2,000 portfolio (idempotent)."""
        if self.store.clock_session(user) is None:
            at = decision_time(self.engine.market.session_dates[0])
            if not any(t == user and a == ACCOUNT for t, a, _ in self.engine.ledger.accounts()):
                self.engine.open_account(user, ACCOUNT, "PRACTICE", at)
                self.engine.seed_sample(user, ACCOUNT, SAMPLE_POSITIONS, {}, at)
            self.store.set_clock(user, 0)
        return self.portfolio(user)

    # -- reads ---------------------------------------------------------------------------------
    def portfolio(self, user: str) -> dict[str, Any]:
        c = self.clock(user)
        st = self._state(user)
        val = self.engine.valuation(st, c.at)
        open_orders = [self._order_view(o) for o in st.orders.values() if OrderStatus(o.status) not in TERMINAL]
        rules = [{"rule_id": rid, "version": r["version"], "status": r["status"], "approval": r.get("approval"),
                  "target_weight": r["params"].get("target_weight"), "upper_band": r["params"].get("upper_band")}
                 for rid, r in sorted(st.rules.items())]
        plans = [{"plan_id": pid, "status": self.engine.plan_status(st, pid), "decision_id": p["decision_id"]}
                 for pid, p in sorted(st.plans.items())]
        return {"mode": "PRACTICE", "evidence": "SYNTHETIC", "clock": c.__dict__ | {"at": c.at.isoformat()},
                "account_version": st.version, "paused": st.paused, "valuation": val, "open_orders": open_orders,
                "rules": rules, "plans": plans, "fees": st.fees, "instruments": self._instruments(),
                "sources": self._sources(c.at), "limitations": LIMITATIONS}

    def scan(self, user: str) -> dict[str, Any]:
        c = self.clock(user)
        st = self._state(user)
        rows, counts = decisions.scan_universe(self.engine, st, {"universe": SCAN_UNIVERSE, "min_edge": "0.0010"},
                                               c.at)
        return {"as_of": c.at.isoformat(), "model_id": "fixture-momentum-v1",
                "model_note": "SYNTHETIC-only illustrative model; not validated; blocked on real data",
                "horizon_sessions": decisions.MOMENTUM_WINDOW, "universe_counts": counts, "instruments": rows,
                "names": self._instruments(), "forecast_range": None,
                "forecast_range_note": "unavailable: no calibrated forecast distribution is validated",
                "sources": self._sources(c.at), "limitations": LIMITATIONS}

    def _instruments(self) -> dict[str, dict[str, str]]:
        return {iid: {"symbol": i.symbol, "name": i.name, "currency": i.currency.value,
                      "asset_class": i.asset_class, "synthetic": str(i.synthetic).lower()}
                for iid, i in sorted(self.engine.market.instruments.items())}

    def _order_view(self, o: Any) -> dict[str, Any]:
        return {"order_id": o.order_id, "instrument_id": o.instrument_id, "side": o.side, "status": o.status,
                "quantity": o.quantity, "notional": o.notional, "filled_qty": o.filled_qty,
                "filled_value": o.filled_value, "reserve_remaining": str(o.reserve_remaining),
                "currency": o.currency, "submitted_at": o.submitted_at, "expires_at": o.expires_at,
                "plan_id": o.plan_id, "decision_id": o.decision_id, "mode": "PRACTICE", "broker": "simulator"}

    def orders(self, user: str) -> dict[str, Any]:
        st = self._state(user)
        evs = self._events(user)
        out = []
        for o in st.orders.values():
            v = self._order_view(o)
            v["fills"] = [e["payload"] for e in evs if e["kind"] == "FILL" and e["payload"]["order_id"] == o.order_id]
            v["events"] = [{"kind": e["kind"], "at": e["occurred_at"], "payload": e["payload"]} for e in evs
                           if e["payload"].get("order_id") == o.order_id and e["kind"] != "FILL"]
            out.append(v)
        return {"orders": sorted(out, key=lambda x: x["submitted_at"]), "mode": "PRACTICE"}

    def journal(self, user: str) -> dict[str, Any]:
        c = self.clock(user)
        st = self._state(user)
        evs = self._events(user)
        entries = []
        for e in evs:
            p = e["payload"]
            entries.append({"seq": e["seq"], "kind": e["kind"], "at": e["occurred_at"],
                            "summary": _summarize(e["kind"], p), "decision_id": p.get("decision_id"),
                            "order_id": p.get("order_id")})
        now_val = self.engine.valuation(st, c.at)
        start = Decimal(_sample_start(self, user))
        fees_cad = Decimal(st.fees.get("CAD", "0"))
        change = Decimal(now_val["total_cad"]) - start
        return {"entries": entries, "summary": {
            "start_value_cad": f"{start:.2f}", "value_cad": now_val["total_cad"], "change_cad": f"{change:.2f}",
            "costs_cad": f"{fees_cad:.2f}", "market_cad": f"{change + fees_cad:.2f}", "as_of": c.at.isoformat(),
            "note": ("Start is the sample portfolio at its seed time. Change = market + costs; there are no "
                     "deposits or withdrawals in the sample. Spread and slippage are inside fill prices "
                     "and are listed per fill.")}}

    def explain(self, user: str, decision_id: str) -> dict[str, Any]:
        for e in self._events(user):
            if e["kind"] == "DECISION_RECORDED" and e["payload"]["decision_id"] == decision_id:
                p = e["payload"]
                return {"decision_id": decision_id, "text": explain(p), "record": p,
                        "status": self._proposal_status(user, p), "execution": self._execution(user, p)}
        raise ServiceError("NOT_FOUND", "no such decision", 404)

    def _execution(self, user: str, rec: dict[str, Any]) -> dict[str, Any]:
        """What actually happened for a decision: its orders (with fills), FX and plan status."""
        st = self._state(user)
        dec = rec["decision_id"]
        evs = self._events(user)
        orders = []
        for o in sorted(st.orders.values(), key=lambda o: o.submitted_at):
            if o.decision_id != dec:
                continue
            v = self._order_view(o)
            v["fills"] = [e["payload"] for e in evs if e["kind"] == "FILL" and e["payload"]["order_id"] == o.order_id]
            orders.append(v)
        plan = next(((pid, p) for pid, p in st.plans.items() if p["decision_id"] == dec), None)
        fx = [e["payload"] for e in evs if e["kind"] == "FX_CONVERTED" and plan and e["payload"].get("plan_id") == plan[0]]
        blocked = [e["payload"]["reasons"] for e in evs
                   if e["kind"] == "POLICY_BLOCKED" and e["payload"].get("decision_id") == dec]
        return {"orders": orders, "fx": fx, "policy_blocks": blocked,
                "plan_id": plan[0] if plan else None,
                "plan_status": self.engine.plan_status(st, plan[0]) if plan else None,
                "simulated": True, "broker": "simulator", "real_orders_sent": 0}

    def proposals(self, user: str) -> dict[str, Any]:
        """Recorded decisions, newest first, with their current status (for Today and Agent)."""
        out = []
        for e in reversed(self._events(user)):
            if e["kind"] != "DECISION_RECORDED":
                continue
            p = e["payload"]
            out.append({"decision_id": p["decision_id"], "rule_id": p["rule_id"], "action": p["action"],
                        "as_of": p["as_of"], "observed_weight": p.get("observed_weight"),
                        "reasons": p.get("reasons", []), "plan": p.get("plan"),
                        "proposal_expires_at": p.get("proposal_expires_at"),
                        "status": self._proposal_status(user, p)})
        return {"proposals": out[:50], "mode": "PRACTICE"}

    # -- chat (read-only queries and drafts) -----------------------------------------------------
    def ask(self, user: str, message: str) -> dict[str, Any]:
        intent = chat.parse(message)
        c = self.clock(user)
        base = {"intent": intent.kind, "sources": self._sources(c.at), "limitations": LIMITATIONS,
                "changes_state": False}
        if intent.kind == "GOAL_ARITHMETIC":
            g = chat.goal_arithmetic(Decimal(intent.params["start"]), Decimal(intent.params["target"]))
            return base | {"answer": g["text"], "facts": g}
        if intent.kind == "PAUSE_HELP":
            st = self._state(user)
            return base | {"answer": ("Your Practice account is paused." if st.paused else
                                      "Use Pause on the Agent tab. Pausing blocks new simulated orders; "
                                      "orders already open are shown separately and are stopped at their "
                                      "next simulated execution (fills already made stand). Chat cannot "
                                      "change your account."),
                           "facts": {"paused": st.paused}}
        if intent.kind == "PORTFOLIO":
            pf = self.portfolio(user)
            v = pf["valuation"]
            lines = [f"{p['instrument_id']}: CAD {p['value_cad']} ({Decimal(p['weight']):.1%})" for p in v["positions"]]
            return base | {"answer": f"Practice portfolio CAD {v['total_cad']} as of {c.date}. " + "; ".join(lines),
                           "facts": v}
        if intent.kind == "SCAN":
            sc = self.scan(user)
            k = sc["universe_counts"]
            cands = [r["instrument_id"] for r in sc["instruments"] if r.get("status") == "CANDIDATE"]
            return base | {"answer": (f"I checked {k['requested']} requested instruments as of {c.date}: "
                                      f"{k['fresh']} fresh, {k['stale']} stale, {k['unknown']} unknown. "
                                      f"Candidates after costs: {', '.join(cands) or 'none'}. The model is an "
                                      "illustrative fixture model, not a validated forecast."),
                           "facts": sc}
        if intent.kind == "DRIFT_EXPLAIN":
            return base | self._drift_facts(user, c)
        if intent.kind == "DRAFT_DRIFT_RULE":
            if intent.problems:
                return base | {"answer": "I could not draft that rule: " + "; ".join(intent.problems) + ".",
                               "facts": intent.params}
            return base | self._draft(user, intent.params, c)
        return base | {"answer": "I can't answer that yet. Open-ended questions need an opt-in language "
                                 "provider, which is not enabled. Try one of these.",
                       "facts": {"supported": chat.SUPPORTED}}

    def _drift_facts(self, user: str, c: Clock) -> dict[str, Any]:
        st = self._state(user)
        v = self.engine.valuation(st, c.at)
        seed_at = decision_time(self.engine.market.session_dates[0])
        moves = []
        for p in v["positions"]:
            b0, _ = self.engine.quote(p["instrument_id"], seed_at)
            if b0 is not None:
                chg = Decimal(p["price"]) / b0.close - 1
                moves.append(f"{p['instrument_id']} price {b0.close} -> {p['price']} ({chg:+.2%})")
        us = next((p for p in v["positions"] if p["instrument_id"] == "syn:us-broad"), None)
        w = Decimal(us["weight"]) if us else Decimal(0)
        rule = st.rules.get(DRIFT_RULE_ID)
        target = rule["params"]["target_weight"] if rule and rule["status"] == "ACTIVE" else None
        why = ("The sample portfolio started with a US-heavy mix; prices have not moved enough to change it."
               if all("+0.00%" in m for m in moves) else "Prices moved by different amounts, so weights shifted.")
        answer = (f"Your US fund is {w:.1%} of the portfolio as of {c.date}. {why} "
                  + (f"Your rule targets {Decimal(target):.0%}." if target else
                     "You have no rebalancing rule yet; you could ask me to draft one, e.g. "
                     "'Keep my US fund at 50% and rebalance above 55%'."))
        return {"answer": answer, "facts": {"us_weight": str(w), "price_moves": moves, "target": target,
                                            "valuation": v}}

    def _draft(self, user: str, prm: dict[str, Any], c: Clock) -> dict[str, Any]:
        st = self._state(user)
        cur = st.rules.get(DRIFT_RULE_ID)
        version = int(cur["version"]) + 1 if cur else 1
        params = {"kind": "drift-rebalance", "model_id": "rule:drift-rebalance-v1",
                  "scope": ["syn:us-broad", "syn:ca-broad"], "target_weight": prm["target_weight"],
                  "upper_band": prm["upper_band"], "overweight_instrument": "syn:us-broad",
                  "underweight_instrument": "syn:ca-broad", "max_order_value": "500", "max_position_weight": "1.0"}
        draft = {"rule_id": DRIFT_RULE_ID, "version": version, "params": params, "mode": "PRACTICE",
                 "expires_after_days": 90, "base_version": cur["version"] if cur else None}
        draft_id = self.store.save_draft(user, DRIFT_RULE_ID, draft)
        diff = []
        for k in ("target_weight", "upper_band", "max_order_value"):
            old = cur["params"].get(k) if cur else None
            if old != params[k]:
                diff.append({"field": k, "from": old, "to": params[k]})
        t, u = Decimal(prm["target_weight"]), Decimal(prm["upper_band"])
        return {"answer": (f"Draft rule: when the US fund is above {u:.0%} at a daily check, sell enough to bring it "
                           f"back to {t:.0%} and buy the Canadian fund with the settled proceeds. Practice mode, "
                           "simulated money, max CAD 500 per order, review after 90 days. Nothing changes until "
                           "you confirm."),
                "facts": {"draft_id": draft_id, "draft": draft, "diff": diff, "requires_confirmation": True}}

    # -- commands --------------------------------------------------------------------------------
    def consent(self, user: str, draft_id: str, approval: str, confirm: bool) -> dict[str, Any]:
        if not confirm:
            raise ServiceError("CONFIRMATION_REQUIRED", "confirm the rule to activate it", 400,
                               "resend with confirm=true after reviewing the preview")
        if approval not in ("REVIEW_FIRST", "AUTOMATIC"):
            raise ServiceError("INVALID_APPROVAL", "approval must be REVIEW_FIRST or AUTOMATIC")
        d = self.store.get_draft(user, draft_id)
        self.clock(user)  # requires a Practice account (raises NO_PRACTICE_ACCOUNT)
        st = self._state(user)
        draft = d["params"]
        cur = st.rules.get(d["rule_id"])
        if d["status"] == "CONSENTED" and cur and int(cur["version"]) == int(draft["version"]):
            return self.portfolio(user)  # idempotent retry
        if (cur["version"] if cur else None) != draft["base_version"]:
            raise ServiceError("DRAFT_OUTDATED", "the rule changed since this draft; ask for a new draft", 409)
        at = self._now(user)
        self.engine.consent_rule(user, ACCOUNT, d["rule_id"], int(draft["version"]),
                                 draft["params"],
                                 expires_at=at + timedelta(days=int(draft["expires_after_days"])), at=at,
                                 approval=approval)
        self.store.mark_draft(draft_id, "CONSENTED")
        return self.portfolio(user)

    def revoke(self, user: str, rule_id: str) -> dict[str, Any]:
        st = self._state(user)
        if rule_id not in st.rules:
            raise ServiceError("NOT_FOUND", "no such rule", 404)
        if st.rules[rule_id]["status"] == "ACTIVE":
            self.engine.revoke_rule(user, ACCOUNT, rule_id, self._now(user))
        return self.portfolio(user)

    def pause(self, user: str) -> dict[str, Any]:
        if not self._state(user).paused:
            self.engine.pause(user, ACCOUNT, self._now(user))
        return self.portfolio(user)

    def resume(self, user: str) -> dict[str, Any]:
        if self._state(user).paused:
            self.engine.resume(user, ACCOUNT, self._now(user))
        return self.portfolio(user)

    def cancel(self, user: str, order_id: str) -> dict[str, Any]:
        st = self._state(user)
        if order_id not in st.orders:
            raise ServiceError("NOT_FOUND", "no such order", 404)
        self.engine.cancel(user, ACCOUNT, order_id, self._now(user), f"cancel:{order_id}")
        return self.orders(user)

    def _now(self, user: str) -> datetime:
        """Command time: the demo clock, or the last ledger event if a step already ran past it."""
        c = self.clock(user)
        evs = self._events(user)
        last = datetime.fromisoformat(evs[-1]["occurred_at"]) if evs else c.at
        return max(c.at, last)

    def evaluate(self, user: str, rule_id: str = DRIFT_RULE_ID) -> dict[str, Any]:
        """Evaluate a rule now. AUTOMATIC rules act; REVIEW_FIRST rules produce a proposal."""
        st = self._state(user)
        rule = st.rules.get(rule_id)
        if rule is None or rule["status"] != "ACTIVE":
            raise ServiceError("CONSENT_REQUIRED", "no active rule; draft and confirm one first", 409)
        if any(p["rule_id"] == rule_id and p["status"] == "ACTIVE" for p in st.plans.values()):
            raise ServiceError("PLAN_IN_PROGRESS", "the previous rebalance is still in progress", 409,
                               "advance the Practice clock to let it finish")
        if self._pending_proposal(user, rule_id) is not None:
            raise ServiceError("PROPOSAL_PENDING", "a proposal is waiting for your review", 409)
        at = self._now(user)
        rec = decisions.run_drift_rule(self.engine, user, ACCOUNT, rule_id, at,
                                       execute=rule.get("approval") == "AUTOMATIC")
        return {"decision": rec, "text": explain(rec), "status": self._proposal_status(user, rec)}

    def approve(self, user: str, decision_id: str, confirm: bool) -> dict[str, Any]:
        if not confirm:
            raise ServiceError("CONFIRMATION_REQUIRED", "confirm to run this Practice rebalance", 400)
        rec = self.explain(user, decision_id)["record"]
        status = self._proposal_status(user, rec)
        if status == "EXECUTED":
            return {"decision_id": decision_id, "status": status, "policy": []}  # idempotent retry
        if status != "AWAITING_APPROVAL":
            raise ServiceError("PROPOSAL_NOT_ACTIONABLE", f"proposal is {status}", 409,
                               "evaluate the rule again for a fresh proposal")
        oid, res = decisions.approve_proposal(self.engine, user, ACCOUNT, rec, self._now(user))
        return {"decision_id": decision_id, "sell_order_id": oid, "policy": res.reasons,
                "status": self._proposal_status(user, rec)}

    def _proposal_status(self, user: str, rec: dict[str, Any]) -> str:
        if rec.get("action") != "REBALANCE":
            return "NO_ACTION"
        st = self._state(user)
        dec = rec["decision_id"]
        submitted = any(o.decision_id == dec for o in st.orders.values())
        if not submitted and any(e["kind"] == "POLICY_BLOCKED" and e["payload"].get("decision_id") == dec
                                 for e in self._events(user)):
            return "BLOCKED"  # the policy gate refused the first leg: nothing was submitted
        if submitted or any(p["decision_id"] == dec for p in st.plans.values()):
            return "EXECUTED"
        if self._now(user) > datetime.fromisoformat(rec["proposal_expires_at"]):
            return "EXPIRED"
        return "AWAITING_APPROVAL"

    def _pending_proposal(self, user: str, rule_id: str) -> dict[str, Any] | None:
        for e in reversed(self._events(user)):
            p = e["payload"]
            if e["kind"] == "DECISION_RECORDED" and p.get("rule_id") == rule_id:
                return p if self._proposal_status(user, p) == "AWAITING_APPROVAL" else None
        return None

    def advance(self, user: str, sessions: int = 1) -> dict[str, Any]:
        """Calendar job: move to the next session(s), process due events, evaluate active rules."""
        if not 1 <= sessions <= 10:
            raise ServiceError("INVALID_STEP", "advance 1 to 10 sessions at a time")
        ran: list[dict[str, Any]] = []
        for _ in range(sessions):
            c = self.clock(user)
            if c.session >= c.last_session:
                raise ServiceError("FIXTURE_END", "the synthetic market has no more sessions", 409)
            nxt = c.session + 1
            at = decision_time(self.engine.market.session_dates[nxt])
            self.engine.advance(user, ACCOUNT, at)
            self.store.set_clock(user, nxt)
            st = self._state(user)
            for rid, r in sorted(st.rules.items()):
                if r["status"] != "ACTIVE" or st.paused:
                    continue
                try:
                    out = self.evaluate(user, rid)
                    ran.append({"rule_id": rid, "decision_id": out["decision"]["decision_id"],
                                "action": out["decision"]["action"], "status": out["status"]})
                except ServiceError as e:
                    ran.append({"rule_id": rid, "skipped": e.code})
        return {"portfolio": self.portfolio(user), "evaluations": ran}


def _sample_start(svc: FoldmarkService, user: str) -> str:
    at = decision_time(svc.engine.market.session_dates[0])
    total = Decimal(0)
    for iid, q in SAMPLE_POSITIONS.items():
        bar, _ = svc.engine.quote(iid, at)
        if bar is None:
            continue
        total += svc.engine.to_base(svc.engine.market.instruments[iid].currency.value, q * bar.close, at)
    return f"{total:.2f}"


def _summarize(kind: str, p: dict[str, Any]) -> str:
    if kind == "FILL":
        return f"Simulated fill {p['quantity']} @ {p['price']} ({p['value']}); slippage {p['slippage_cost']}"
    if kind == "FX_CONVERTED":
        return (f"Converted {p['from_currency']} {p['from_amount']} at {p['rate']} -> {p['to_currency']} "
                f"{p['to_amount']} after fee {p['fee']}")
    if kind == "DECISION_RECORDED":
        reasons = ", ".join(r[0] for r in p.get("reasons", [])) or "see record"
        return f"Decision {p['action']} ({reasons})"
    if kind == "POLICY_BLOCKED":
        return "Blocked by policy: " + ", ".join(r[0] for r in p["reasons"])
    if kind == "ORDER_SUBMITTED":
        amt = p["quantity"] or f"CAD {p['notional']}"
        return f"Practice order {p['side']} {amt} {p['instrument_id']}"
    if kind == "SETTLEMENT":
        return "Sale proceeds settled"
    if kind == "RULE_CONSENTED":
        return f"Rule {p['rule_id']} v{p['version']} approved ({p.get('approval')})"
    return kind.replace("_", " ").capitalize()

