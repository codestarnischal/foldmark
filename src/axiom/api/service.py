"""Typed Practice service: every operation is scoped to the authenticated user's own account.

The service is the only path from the API to the engine. It never submits to a broker (no broker
adapter exists), and chat output can only create drafts. State changes need an explicit command
with ``confirm=True`` where the product requires a confirmation.

Simulated time: the fixture market covers 2026-01-05..2026-04-07. Each user's Practice account has
a demo clock (a session index). ``advance`` moves the clock to the next session's decision time and
processes due simulator events. Two calendar jobs then run once per session (``axiom.execution.jobs``):
``forecast:<session>`` records and scores the market's forecast distributions, and
``rules:<user>:<session>`` evaluates the user's active rules. The background worker
(``axiom.api.worker``) catches those jobs up after a restart, plays the demo clock for users who
turned autoplay on, and re-checks ledger and forecast integrity, halting all writes if a check fails.

Every public method is called with ``self.lock`` held (the API and the worker share it).
"""

from __future__ import annotations

import functools
import os
import threading
import time
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

from axiom.api import ask as ask_flows
from axiom.api import llm as llm_mod
from axiom.api.config import Settings
from axiom.api.product import ACCOUNT, DRIFT_RULE_ID, LEDGER_SOURCE, LIMITATIONS, ServiceError
from axiom.api.store import ProductStore
from axiom.execution import decisions, jobs
from axiom.execution import forecast as fc
from axiom.execution.acceptance import FIXTURE_DIR, explain
from axiom.execution.engine import PracticeEngine
from axiom.execution.fixtures import FIXTURE_ID, MarketStream, decision_time
from axiom.execution.ledger import Ledger, LedgerError, ReconciliationError
from axiom.execution.state import TERMINAL, OrderStatus
from axiom.paths import repo_root

US_FUND, CA_FUND = "syn:us-broad", "syn:ca-broad"
SAMPLE_POSITIONS = {US_FUND: Decimal("57"), CA_FUND: Decimal("34.4")}
SCAN_UNIVERSE = ["syn:us-broad", "syn:ca-broad", "syn:alpha", "syn:beta", "syn:gamma", "syn:delta",
                 "syn:thin", "syn:omega"]
AUTOPLAY_MIN_SECONDS, AUTOPLAY_MAX_SECONDS = 5, 300
JOB_LEASE_SECONDS = 30.0
__all__ = ["ACCOUNT", "DRIFT_RULE_ID", "LIMITATIONS", "FoldmarkService", "ServiceError"]


@dataclass
class Clock:
    session: int
    at: datetime
    date: str
    last_session: int


class FoldmarkService:
    def __init__(self, settings: Settings, fixture_dir: Path | None = None,
                 llm: llm_mod.LLMBoundary | None = None) -> None:
        settings.validate()
        self.settings = settings
        # Off unless FOLDMARK_LLM_PROVIDER is set; an invalid setting stops start-up (fail closed).
        self.llm = llm if llm is not None else llm_mod.from_env(os.environ)
        self.store = ProductStore(settings.product_db, code_ttl=settings.code_ttl_seconds,
                                  max_attempts=settings.code_max_attempts,
                                  max_sends_per_hour=settings.code_max_sends_per_hour,
                                  session_ttl=settings.session_ttl_seconds, mailbox=settings.mailbox)
        self.engine = PracticeEngine(Ledger(settings.ledger_db),
                                     MarketStream(fixture_dir or repo_root() / FIXTURE_DIR))
        self.forecasts = fc.ForecastStore(settings.engine_db)
        self.jobs = jobs.JobStore(settings.engine_db)
        self.lock = threading.RLock()  # one writer at a time: the API and the worker share it
        self.owner = f"svc-{os.getpid()}-{uuid.uuid4().hex[:8]}"  # job lease holder id
        self.halted: str | None = None
        self.integrity: dict[str, Any] = {"ok": None, "checked_at": None, "detail": "not checked yet"}
        self.worker_info: dict[str, Any] = {"running": False, "started_at": None, "last_tick_at": None,
                                            "ticks": 0, "last_error": None, "tick_seconds": None}
        with self.lock:
            self.check_integrity(full=True)  # safe restart: replay and reconcile before serving

    def close(self) -> None:
        self.engine.ledger.close()
        self.store.close()
        self.forecasts.close()
        self.jobs.close()

    # -- integrity and fail-closed halt ----------------------------------------------------------
    def check_integrity(self, full: bool = False) -> bool:
        """Verify the ledger hash chain and stored forecast hashes; ``full`` also replays and
        reconciles every account. Any failure halts all writes until an operator investigates."""
        try:
            self.engine.ledger.verify_chain()
            if full:
                for t, a, _ in self.engine.ledger.accounts():
                    self.engine.ledger.load(t, a)  # raises ReconciliationError on a mismatch
            bad = self.forecasts.check_hashes()
            if bad:
                raise ReconciliationError(f"{len(bad)} forecast records fail their hash check")
        except ReconciliationError as e:
            self.integrity = {"ok": False, "checked_at": _utcnow(), "detail": str(e)}
            self.halt(f"integrity check failed: {e}")
            return False
        self.integrity = {"ok": True, "checked_at": _utcnow(),
                          "detail": "ledger hash chain verified" + (", accounts reconciled" if full else "")
                          + ", forecast hashes verified"}
        return True

    def halt(self, reason: str) -> None:
        self.halted = reason
        self.store.stop_all_autoplay("engine halted")

    def _guard(self) -> None:
        if self.halted:
            raise ServiceError("ENGINE_HALTED", "the engine stopped after an integrity check failed; nothing "
                               "will run until an operator investigates", 503, "contact support")
        self.refuse_during_incident()

    def refuse_during_incident(self) -> None:
        """Incident shutdown, opened by an operator (``axiom ops incident open``). Read from the
        database on every call, so a shutdown raised by another process applies at once and
        survives a restart."""
        if self.store.incident() is not None:
            raise ServiceError("INCIDENT_SHUTDOWN", "Foldmark is shut down while its operator investigates an "
                               "incident. Your Practice account is unchanged and nothing will run until "
                               "the shutdown is lifted.", 503, "try again later")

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
        self.refuse_during_incident()
        ticket = self.store.request_code(email)
        out = {"status": "CODE_SENT_IF_ALLOWED",
               "delivery": "local demo mailbox" if self.settings.mailbox == "local" else "none"}
        if ticket is not None:
            out["demo_ticket"] = ticket  # opens this request's message in the demo inbox
        return out

    def verify_code(self, email: str, code: str) -> dict[str, Any]:
        self.refuse_during_incident()
        token, user, created = self.store.verify_code(email, code)
        return {"token": token, "user_id": user, "new_user": created,
                "has_practice_account": self.store.clock_session(user) is not None}

    # -- onboarding ----------------------------------------------------------------------------
    def start_sample(self, user: str) -> dict[str, Any]:
        """Open the Practice account with the sample CAD 2,000 portfolio (idempotent)."""
        self._guard()
        if self.store.clock_session(user) is None:
            at = decision_time(self.engine.market.session_dates[0])
            if not any(t == user and a == ACCOUNT for t, a, _ in self.engine.ledger.accounts()):
                self.engine.open_account(user, ACCOUNT, "PRACTICE", at)
                self.engine.seed_sample(user, ACCOUNT, SAMPLE_POSITIONS, {}, at)
            self.store.set_clock(user, 0)
            # Session 0's calendar jobs run now, in the request, as every later session's do in
            # ``advance``: the worker only ever catches up jobs that a crash left undone.
            self.ensure_market(0)
            self.run_rules_job(user, 0)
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
                "names": self._instruments(), "forecast_ids": self._forecast_ids(c.session),
                "forecasts_endpoint": "/v1/forecasts",
                "sources": self._sources(c.at), "limitations": LIMITATIONS}

    def _forecast_ids(self, session: int) -> dict[str, dict[str, str]]:
        """Stored forecast records behind this session's scan, by instrument and horizon."""
        self.ensure_market(session)
        out: dict[str, dict[str, str]] = {}
        for r in self.forecasts.forecasts(session=session):
            out.setdefault(r["instrument_id"], {})[str(r["horizon_sessions"])] = r["forecast_id"]
        return out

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

    # -- Ask Foldmark (read-only flows; they save drafts and receipts, never account changes) -------
    def ask(self, user: str, message: str) -> dict[str, Any]:
        """Answer one Ask message from typed engine facts (``axiom.api.ask``). The controls an
        answer offers are the separate, confirmed commands below; chat cannot invoke them."""
        return ask_flows.respond(self, user, message, self.llm)

    def ask_tools(self) -> dict[str, Any]:
        return {"tools": ask_flows.allowlist(),
                "kinds": {"READ": "reads engine records; writes nothing",
                          "DRAFT": "saves a draft that changes nothing until you confirm it",
                          "AUDIT": "appends an immutable receipt of what was shown"},
                "commands_outside_chat": ["POST /v1/rules/consent", "POST /v1/practice/run",
                                          "POST /v1/proposals/{id}/approve", "POST /v1/account/pause",
                                          "POST /v1/account/resume"],
                "deterministic_flows": sorted(ask_flows.CRITICAL_FLOWS),
                "language_model": self.llm.status()}

    def draft_rule(self, user: str, prm: dict[str, Any]) -> dict[str, Any]:
        """Save a versioned drift-rule draft (idempotent). Nothing changes until consent."""
        st = self._state(user)
        cur = st.rules.get(DRIFT_RULE_ID)
        version = int(cur["version"]) + 1 if cur else 1
        target, upper = str(prm["target_weight"]), str(prm["upper_band"])
        params = {"kind": "drift-rebalance", "model_id": "rule:drift-rebalance-v1",
                  "scope": [US_FUND, CA_FUND], "target_weight": target, "upper_band": upper,
                  "overweight_instrument": US_FUND, "underweight_instrument": CA_FUND,
                  "max_order_value": "500", "max_position_weight": "1.0"}
        typed = {
            "target": {"instrument_id": US_FUND, "weight": target,
                       "canadian_weight": prm.get("ca_weight"),
                       "from": prm.get("target_from", "your message")},
            "trigger": {"kind": "ABOVE_UPPER_BAND", "upper_band": upper, "one_sided": True,
                        "check": "once per session, at the 17:00 ET decision time",
                        "band_from": prm.get("band_from", "your message"),
                        "action": (f"sell {US_FUND} back to the target, then buy {CA_FUND} with "
                                   "the settled proceeds")},
            "scope": {"account": ACCOUNT, "instruments": [US_FUND, CA_FUND]},
            "mode": "PRACTICE",
            "limits": {"max_order_value_cad": "500", "max_position_weight": "1.0"},
            "expiry": {"review_after_days": 90, "counted_from": "your confirmation"},
            "approval": "chosen when you confirm: REVIEW_FIRST or AUTOMATIC"}
        draft = {"rule_id": DRIFT_RULE_ID, "version": version, "params": params, "mode": "PRACTICE",
                 "expires_after_days": 90, "base_version": cur["version"] if cur else None,
                 "typed": typed}
        draft_id = self.store.save_draft(user, DRIFT_RULE_ID, draft)
        old = cur["params"] if cur else {}
        diff = []
        for k in ("target_weight", "upper_band", "max_order_value", "max_position_weight", "scope"):
            if old.get(k) != params[k]:
                show = (lambda v: ", ".join(v) if isinstance(v, list) else v)  # noqa: E731
                diff.append({"field": k, "from": show(old.get(k)) if k in old else None,
                             "to": show(params[k])})
        if cur is None:
            diff += [{"field": "mode", "from": None, "to": "PRACTICE"},
                     {"field": "expires_after_days", "from": None, "to": "90"}]
        return {"draft_id": draft_id, "draft": draft, "diff": diff, "requires_confirmation": True}

    def receipt(self, user: str, receipt_id: str) -> dict[str, Any]:
        return self.store.get_receipt(user, receipt_id)

    def practice_run(self, user: str, run_id: str, confirm: bool) -> dict[str, Any]:
        """Run a confirmed Practice-run draft: advance the demo clock over its sessions (each
        session's calendar jobs check the rule), then append an activity receipt. Idempotent: a
        finished run returns its stored result. Simulated money only."""
        self._guard()
        if not confirm:
            raise ServiceError("CONFIRMATION_REQUIRED", "confirm to run this rule in Practice", 400,
                               "resend with confirm=true after reviewing the schedule")
        run = self.store.get_run(user, run_id)
        if run["status"] == "DONE":
            return run["result"] | {"idempotent_replay": True}
        if run["status"] != "DRAFT":
            raise ServiceError("RUN_NOT_STARTABLE", f"this run is {run['status'].lower()}", 409,
                               "ask for a new Practice run")
        st = self._state(user)
        c = self.clock(user)
        rule = st.rules.get(run["rule_id"])
        if rule is None or rule["status"] != "ACTIVE" or int(rule["version"]) != run["rule_version"]:
            raise ServiceError("RULE_CHANGED", "the rule changed since this run was drafted", 409,
                               "ask for a new Practice run")
        if st.paused:
            raise ServiceError("ACCOUNT_PAUSED", "your Practice account is paused", 409,
                               "resume it first")
        if c.session != run["start_session"]:
            raise ServiceError("RUN_OUTDATED", "the Practice clock moved since this run was drafted",
                               409, "ask for a new Practice run")
        if c.session + run["sessions"] > c.last_session:
            raise ServiceError("FIXTURE_END", "the synthetic market has too few sessions left", 409)
        seq0 = self._events(user)[-1]["seq"]
        self.store.set_run(run_id, "RUNNING")
        evaluations: list[dict[str, Any]] = []
        try:
            for _ in range(run["sessions"]):
                evaluations.extend(self.advance(user, 1)["evaluations"])
        except ServiceError as e:
            self.store.set_run(run_id, "FAILED", {"error": e.code, "message": str(e)})
            raise
        c2 = self.clock(user)
        activity = [{"seq": e["seq"], "kind": e["kind"], "at": e["occurred_at"],
                     "summary": _summarize(e["kind"], e["payload"]),
                     "decision_id": e["payload"].get("decision_id"),
                     "order_id": e["payload"].get("order_id")}
                    for e in self._events(user) if e["seq"] > seq0]
        pf = self.portfolio(user)
        body = {"run_id": run_id, "rule_id": run["rule_id"], "rule_version": run["rule_version"],
                "mode": "PRACTICE", "sessions": run["sessions"],
                "from": {"session": run["start_session"], "date": c.date},
                "to": {"session": c2.session, "date": c2.date},
                "evaluations": evaluations, "activity": activity,
                "value_cad": pf["valuation"]["total_cad"], "paused": pf["paused"],
                "open_orders": [o["order_id"] for o in pf["open_orders"]],
                "evidence": "SIMULATED", "real_orders_sent": 0}
        rid = self.store.record_receipt(user, "practice-run", body)
        result = body | {"receipt_id": rid, "status": "DONE"}
        self.store.set_run(run_id, "DONE", result)
        return result

    # -- commands --------------------------------------------------------------------------------
    def consent(self, user: str, draft_id: str, approval: str, confirm: bool) -> dict[str, Any]:
        self._guard()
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
        self._guard()
        st = self._state(user)
        if rule_id not in st.rules:
            raise ServiceError("NOT_FOUND", "no such rule", 404)
        if st.rules[rule_id]["status"] == "ACTIVE":
            self.engine.revoke_rule(user, ACCOUNT, rule_id, self._now(user))
        return self.portfolio(user)

    def pause(self, user: str) -> dict[str, Any]:
        """Pause the whole Practice account. The receipt records what pausing covered and what
        was still open at that moment, from the ledger."""
        self._guard()
        was = self._state(user).paused
        if not was:
            self.engine.pause(user, ACCOUNT, self._now(user))
        facts = ask_flows.pause_facts(self, user)
        st = self._state(user)
        body = {"action": "PAUSE", "already_paused": was, "account_version": st.version,
                "at": self._now(user).isoformat(), "scopes": facts["scopes"],
                "open_orders": [o["order_id"] for o in facts["open_orders"]],
                "can_still_fill": facts["can_still_fill"], "when_paused": facts["when_paused"],
                "settlements": facts["settlements"], "mode": "PRACTICE"}
        return self.portfolio(user) | {"pause_receipt": self.store.record_receipt(user, "pause", body),
                                       "pause_facts": facts}

    def resume(self, user: str) -> dict[str, Any]:
        self._guard()
        if self._state(user).paused:
            self.engine.resume(user, ACCOUNT, self._now(user))
        return self.portfolio(user)

    def cancel(self, user: str, order_id: str) -> dict[str, Any]:
        self._guard()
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
        self._guard()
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

    def approve(self, user: str, decision_id: str, confirm: bool,
                sheet_digest: str | None = None) -> dict[str, Any]:
        """Approve a Practice proposal. With ``sheet_digest`` (as Ask shows it), the approval is
        bound to that exact order sheet: any difference is refused. The result is read back from
        the Practice ledger, the authoritative record."""
        self._guard()
        if not confirm:
            raise ServiceError("CONFIRMATION_REQUIRED", "confirm to run this Practice rebalance", 400)
        rec = self.explain(user, decision_id)["record"]
        if sheet_digest is not None and (rec.get("action") != "REBALANCE" or ask_flows.practice_order_sheet(
                user, rec).digest != sheet_digest):
            raise ServiceError("SHEET_MISMATCH", "this approval is for a different order sheet", 409,
                               "review the proposal again and approve what it shows now")
        status = self._proposal_status(user, rec)
        if status == "EXECUTED":
            return {"decision_id": decision_id, "status": status, "policy": [],
                    "orders": self._execution(user, rec)["orders"]}  # idempotent retry
        if status != "AWAITING_APPROVAL":
            raise ServiceError("PROPOSAL_NOT_ACTIONABLE", f"proposal is {status}", 409,
                               "evaluate the rule again for a fresh proposal")
        oid, res = decisions.approve_proposal(self.engine, user, ACCOUNT, rec, self._now(user))
        return {"decision_id": decision_id, "sell_order_id": oid, "policy": res.reasons,
                "status": self._proposal_status(user, rec),
                "orders": self._execution(user, rec)["orders"], "authoritative": LEDGER_SOURCE}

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
        """Move the demo clock to the next session(s): process due simulator events, then run that
        session's calendar jobs (forecasts, then this user's rules)."""
        self._guard()
        if not 1 <= sessions <= 10:
            raise ServiceError("INVALID_STEP", "advance 1 to 10 sessions at a time")
        ran: list[dict[str, Any]] = []
        for _ in range(sessions):
            c = self.clock(user)
            if c.session >= c.last_session:
                raise ServiceError("FIXTURE_END", "the synthetic market has no more sessions", 409)
            nxt = c.session + 1
            at = decision_time(self.engine.market.session_dates[nxt])
            self.ensure_market(nxt)  # first: if it cannot run, the clock has not moved
            self.engine.advance(user, ACCOUNT, at)
            self.store.set_clock(user, nxt)
            ran.extend(self.run_rules_job(user, nxt).get("evaluations", []))
        return {"portfolio": self.portfolio(user), "evaluations": ran}

    # -- calendar jobs ---------------------------------------------------------------------------
    def ensure_market(self, session: int) -> None:
        """Run ``forecast:<s>`` for every session up to ``session``, in order (each runs once)."""
        done = self.jobs.done_keys("forecast:")
        for s in range(session + 1):
            key = f"forecast:{s}"
            if key in done:
                continue
            out = jobs.run_once(self.jobs, key, "forecast", s, functools.partial(self._forecast_job, s),
                                owner=self.owner, lease_s=JOB_LEASE_SECONDS)
            if out.status not in ("DONE", "ALREADY_DONE"):
                raise ServiceError("JOB_PENDING", f"forecast job for session {s} is {out.status.lower()}", 503,
                                   "the background engine retries it; try again shortly")

    def _forecast_job(self, session: int) -> dict[str, Any]:
        return dict(fc.record_session(self.engine, self.forecasts, session))

    def run_rules_job(self, user: str, session: int) -> dict[str, Any]:
        out = jobs.run_once(self.jobs, f"rules:{user}:{session}", "rules", session,
                            lambda: self._rules_job(user, session), owner=self.owner, lease_s=JOB_LEASE_SECONDS)
        if out.status == "GAVE_UP":
            raise ServiceError("JOB_FAILED", "this session's rule check failed repeatedly", 503, "contact support")
        if out.status == "LEASED":
            return {"session": session, "evaluations": [], "pending": "another run holds this job"}
        return out.result or {}

    def _rules_job(self, user: str, session: int) -> dict[str, Any]:
        """Evaluate each active rule once for ``session``. Idempotent on its own: a rule that already
        has a decision in this session is not decided again. If an earlier run crashed after
        recording an AUTOMATIC decision but before starting its plan, the plan is started now
        (the policy gate still checks it, so any change since the decision blocks it)."""
        st = self._state(user)
        c = self.clock(user)
        if c.session != session:
            return {"session": session, "evaluations": [], "skipped": "CLOCK_MOVED_ON"}
        if st.paused:
            return {"session": session, "evaluations": [], "skipped": "PAUSED"}
        days = self.engine.market.session_dates
        lo = decision_time(days[session])
        hi = decision_time(days[session + 1]) if session + 1 < len(days) else None
        ran: list[dict[str, Any]] = []
        for rid, r in sorted(st.rules.items()):
            if r["status"] != "ACTIVE":
                continue
            prior = self._session_decision(user, rid, lo, hi)
            if prior is not None:
                status = self._proposal_status(user, prior)
                item = {"rule_id": rid, "decision_id": prior["decision_id"], "action": prior["action"],
                        "existing": True}
                if (r.get("approval") == "AUTOMATIC" and status == "AWAITING_APPROVAL"
                        and int(prior["rule_version"]) == int(r["version"])):
                    decisions.approve_proposal(self.engine, user, ACCOUNT, prior, self._now(user))
                    item["resumed"] = True
                ran.append(item | {"status": self._proposal_status(user, prior)})
                continue
            try:
                out = self.evaluate(user, rid)
                ran.append({"rule_id": rid, "decision_id": out["decision"]["decision_id"],
                            "action": out["decision"]["action"], "status": out["status"]})
            except ServiceError as e:
                ran.append({"rule_id": rid, "skipped": e.code})
        return {"session": session, "evaluations": ran}

    def _session_decision(self, user: str, rule_id: str, lo: datetime, hi: datetime | None) -> dict[str, Any] | None:
        for e in reversed(self._events(user)):
            p = e["payload"]
            if e["kind"] != "DECISION_RECORDED" or p.get("rule_id") != rule_id:
                continue
            t = datetime.fromisoformat(p["as_of"])
            if t >= lo and (hi is None or t < hi):
                return p
        return None

    # -- autoplay and the worker tick ------------------------------------------------------------
    def set_autoplay(self, user: str, enabled: bool, interval: int) -> dict[str, Any]:
        if not AUTOPLAY_MIN_SECONDS <= interval <= AUTOPLAY_MAX_SECONDS:
            raise ServiceError("INVALID_INTERVAL",
                               f"choose {AUTOPLAY_MIN_SECONDS} to {AUTOPLAY_MAX_SECONDS} seconds per session")
        c = self.clock(user)  # requires a Practice account
        if enabled:
            self._guard()
            if c.session >= c.last_session:
                raise ServiceError("FIXTURE_END", "the synthetic market has no more sessions", 409)
            self.store.set_autoplay(user, True, interval, time.time() + interval)
        else:
            self.store.set_autoplay(user, False, interval, None, "stopped by you")
        return self.autoplay_status(user)

    def autoplay_status(self, user: str) -> dict[str, Any]:
        a = self.store.autoplay(user)
        nxt = a.pop("next_at")
        a["next_step_at"] = datetime.fromtimestamp(nxt, UTC).isoformat() if nxt else None
        a["note"] = ("Each step advances the demo market one session: the same as pressing Advance. "
                     "Simulated money only.")
        return a

    def autoplay_tick(self, now: float) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for user, interval in self.store.autoplay_due(now):
            try:
                self.advance(user, 1)
                c = self.clock(user)
                if c.session >= c.last_session:
                    self.store.set_autoplay(user, False, interval, None, "reached the end of the synthetic market")
                else:
                    self.store.set_autoplay(user, True, interval, now + interval)
                out.append({"advanced": True, "session": c.session})
            except ServiceError as e:  # fail closed for this user: stop autoplay and say why
                self.store.set_autoplay(user, False, interval, None, f"{e.code}: {e}")
                out.append({"advanced": False, "stopped": e.code})
            except Exception as e:  # unexpected: stop this user's autoplay, then surface the error
                self.store.set_autoplay(user, False, interval, None, f"stopped after an error ({type(e).__name__})")
                raise
        return out

    def worker_tick(self, now: float | None = None) -> dict[str, Any]:
        """One pass of the background engine. Caller holds ``self.lock``."""
        now = time.time() if now is None else now
        info = self.worker_info
        info["ticks"] += 1
        info["last_tick_at"] = datetime.fromtimestamp(now, UTC).isoformat()
        if self.halted:
            return {"halted": self.halted}
        if self.store.incident() is not None:
            return {"incident": True}  # nothing runs during an incident shutdown
        last = info.get("last_check_ts")
        if last is None or now - last >= self.settings.chain_check_seconds:
            info["last_check_ts"] = now
            if not self.check_integrity():
                return {"halted": self.halted}
        clocks = self.store.clocks()
        errors: list[str] = []
        if clocks:
            try:
                self.ensure_market(max(s for _, s in clocks))
            except Exception as e:  # recorded on the job; surfaced in status
                errors.append(f"market: {type(e).__name__}: {e}")
        done = self.jobs.done_keys("rules:")
        caught_up = 0
        for user, s in clocks:
            if f"rules:{user}:{s}" in done:
                continue
            try:
                if "pending" not in self.run_rules_job(user, s):  # not held by a live lease
                    caught_up += 1
            except Exception as e:
                errors.append(f"rules job: {type(e).__name__}")
        try:
            played = self.autoplay_tick(now)
        except Exception as e:
            errors.append(f"autoplay: {type(e).__name__}")
            played = []
        info["last_error"] = "; ".join(errors) if errors else info.get("last_error")
        if errors:
            info["last_error_at"] = info["last_tick_at"]
        return {"caught_up": caught_up, "autoplay": played, "errors": errors}

    # -- forecasts and status --------------------------------------------------------------------
    def forecast_view(self, user: str, horizon: int | None = None) -> dict[str, Any]:
        """This session's forecast records for the user's clock. Nothing recorded after the user's
        session, and no score whose outcome lies after it, is returned."""
        if horizon is not None and horizon not in fc.HORIZONS:
            raise ServiceError("INVALID_HORIZON", f"horizon must be one of {list(fc.HORIZONS)}")
        c = self.clock(user)
        self.ensure_market(c.session)
        st = self._state(user)
        names = self._instruments()
        days = self.engine.market.session_dates
        rows = []
        for r in self.forecasts.forecasts(session=c.session):
            if horizon is not None and r["horizon_sessions"] != horizon:
                continue
            m = r["maturity_session"]
            rows.append({"forecast_id": r["forecast_id"], "instrument_id": r["instrument_id"],
                         "name": names.get(r["instrument_id"], {}).get("name"), "currency": r["currency"],
                         "held": st.qty(r["instrument_id"]) > 0, "horizon_sessions": r["horizon_sessions"],
                         "as_of": r["as_of"], "maturity_date": days[m].isoformat() if m is not None else None,
                         "mean": r["distribution"]["mean"], "sd": r["distribution"]["sd"],
                         "quantiles": r["quantiles"], "expected_net": r["expected_net"],
                         "est_round_trip_cost": r["est_round_trip_cost"],
                         "sd_floor_applied": r["distribution"]["sd_floor_applied"]})
        hs = [horizon] if horizon is not None else list(fc.HORIZONS)
        recent = []
        for sc in reversed(self.forecasts.scores(max_maturity=c.session)):
            rec = self.forecasts.get(sc["forecast_id"])
            if rec is None or rec["horizon_sessions"] not in hs or sc["status"] != "SCORED":
                continue
            if st.qty(rec["instrument_id"]) <= 0:
                continue
            recent.append({"forecast_id": rec["forecast_id"], "instrument_id": rec["instrument_id"],
                           "horizon_sessions": rec["horizon_sessions"], "made_at": rec["as_of"],
                           "q10": rec["quantiles"]["0.10"], "q90": rec["quantiles"]["0.90"],
                           "realized_return": sc["realized_return"], "realized_date": sc["realized_date"],
                           "in_80": sc["in_80"]})
            if len(recent) >= 6:
                break
        return {"model_id": fc.MODEL_ID, "model_version": fc.MODEL_VERSION, "model_note": fc.NOTE,
                "as_of": c.at.isoformat(), "session": c.session, "horizons": hs,
                "quantity": "simple return over the horizon, in the instrument's own currency",
                "forecasts": rows, "coverage": self.forecasts.coverage(c.session) or [],
                "calibration": [fc.calibration(self.forecasts, h, c.session) for h in hs],
                "recent_outcomes": recent, "evidence": "SYNTHETIC", "sources": self._sources(c.at),
                "limitations": LIMITATIONS}

    def forecast_detail(self, user: str, forecast_id: str) -> dict[str, Any]:
        c = self.clock(user)
        rec = self.forecasts.get(forecast_id)
        if rec is None or rec["session"] > c.session:  # never reveal a record from the user's future
            raise ServiceError("NOT_FOUND", "no such forecast", 404)
        m = rec["maturity_session"]
        score = self.forecasts.score_of(forecast_id) if m is not None and m <= c.session else None
        return {"record": rec, "score": score,
                "score_status": score["status"] if score else ("PENDING" if m is not None else "NO_MATURITY_IN_FIXTURE")}

    def engine_health(self) -> dict[str, Any]:
        """Public, user-free health of the background engine."""
        info = self.worker_info
        age = None
        if info.get("last_tick_at"):
            age = round(time.time() - datetime.fromisoformat(info["last_tick_at"]).timestamp(), 1)
        js = self.jobs.summary()
        return {"worker": {"enabled": self.settings.worker, "running": info["running"],
                           "started_at": info["started_at"], "last_tick_at": info["last_tick_at"],
                           "tick_age_seconds": age, "ticks": info["ticks"], "tick_seconds": info["tick_seconds"]},
                "halted": self.halted is not None, "integrity": self.integrity,
                "incident": self._incident_public(),
                "jobs": {"counts": js["counts"], "failed": len(js["failed"]),
                         "last_finished_at": js["last_finished_at"]},
                "forecast_store": self.forecasts.counts()}

    def _incident_public(self) -> dict[str, Any]:
        """Whether an incident shutdown is open and since when; the operator's reason is not shown."""
        inc = self.store.incident()
        return {"open": inc is not None, "since": inc["opened_at"] if inc else None}

    def system_status(self, user: str) -> dict[str, Any]:
        out = self.engine_health() | {"halt_reason": self.halted, "mode": "PRACTICE", "live_trading": False,
                                      "real_orders_sent": 0, "worker_last_error": self.worker_info.get("last_error"),
                                      "ask": {"language_model": self.llm.status(),
                                              "tools": len(ask_flows.TOOLS)}}
        s = self.store.clock_session(user)
        if s is not None:
            rj = self.jobs.get(f"rules:{user}:{s}")
            fj = self.jobs.get(f"forecast:{s}")
            out["you"] = {"session": s, "last_session": len(self.engine.market.session_dates) - 1,
                          "date": self.engine.market.session_dates[s].isoformat(),
                          "rules_job": rj["status"] if rj else "NOT_RUN",
                          "forecast_job": fj["status"] if fj else "NOT_RUN",
                          "autoplay": self.autoplay_status(user)}
        return out


def _utcnow() -> str:
    return datetime.now(UTC).isoformat()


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

