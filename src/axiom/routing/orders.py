"""Immutable order ledger, transactional outbox, broker-event de-duplication, circuit breaker and
the dispatcher that connects them to a broker adapter.

Rules this module enforces (each has a test and a drill scenario):

* An order is created and queued in one transaction (no order without its outbox row, no row
  without its order). The client order id is derived from the sheet digest, so a retried create
  returns the existing order.
* The risk service runs at creation and again immediately before dispatch, with fresh facts.
* Pause and the kill switch are checked under the submit lock, after the risk re-check, as the
  last step before the broker call (see ``SubmitGate``).
* The SUBMITTING record is committed before the broker call. A timeout, an unexpected error or a
  crash leaves the order UNKNOWN; it is reconciled by lookup before anything is resent, and a
  resend reuses the same client order id.
* Broker events are applied once (keyed by execution id or event id); late fills after a cancel
  are applied and flagged; fills for unknown orders and overfills trip the circuit breaker.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

from axiom.routing._db import append_only, connect, tx
from axiom.routing.approvals import ApprovalBook
from axiom.routing.broker import (
    BrokerAdapter,
    BrokerEvent,
    BrokerOrderState,
    BrokerRejected,
    BrokerTimeout,
    BrokerUnavailable,
    ScopeError,
    SubmitRequest,
)
from axiom.routing.contracts import (
    CAN_STILL_FILL,
    TERMINAL,
    OrderSheet,
    OrderStatus,
    OrderType,
    TenantMode,
)
from axiom.routing.modes import (
    DeploymentControls,
    OperatorAuthorization,
    SubmissionBlocked,
    SubmitGate,
    TenantModeBook,
)
from axiom.routing.risk import (
    AccountFacts,
    AuthorityFacts,
    ControlFacts,
    LiveFacts,
    MarketFacts,
    RiskDecision,
    RiskFacts,
    RiskService,
)
from axiom.security.signing import canonical_json

SCHEMA_VERSION = 1
GENESIS = "0" * 64


class ModeIsolationError(RuntimeError):
    pass


class LedgerTampered(RuntimeError):
    pass


def _ts(dt: datetime) -> str:
    if dt.tzinfo is None:
        raise ValueError("timestamps must be timezone-aware")
    return dt.astimezone(UTC).isoformat()


_DDL = """
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS orders (
  client_order_id TEXT PRIMARY KEY,
  tenant TEXT NOT NULL,
  account TEXT NOT NULL,
  mode TEXT NOT NULL,
  sheet TEXT NOT NULL,
  sheet_digest TEXT NOT NULL UNIQUE,
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS order_events (
  seq INTEGER PRIMARY KEY AUTOINCREMENT,
  client_order_id TEXT NOT NULL REFERENCES orders(client_order_id),
  kind TEXT NOT NULL,
  payload TEXT NOT NULL,
  occurred_at TEXT NOT NULL,
  prev_hash TEXT NOT NULL,
  hash TEXT NOT NULL UNIQUE
);
CREATE INDEX IF NOT EXISTS order_events_by_order ON order_events(client_order_id, seq);
CREATE TABLE IF NOT EXISTS outbox (
  client_order_id TEXT PRIMARY KEY REFERENCES orders(client_order_id),
  state TEXT NOT NULL,             -- PENDING | CLAIMED | AWAIT_RECONCILE | DONE
  attempts INTEGER NOT NULL DEFAULT 0,
  not_found INTEGER NOT NULL DEFAULT 0,
  next_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS receipts (
  dedup_key TEXT PRIMARY KEY,
  client_order_id TEXT NOT NULL,
  received_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS orphans (
  seq INTEGER PRIMARY KEY AUTOINCREMENT,
  dedup_key TEXT NOT NULL UNIQUE,
  client_order_id TEXT NOT NULL,
  event TEXT NOT NULL,
  received_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS breaker_events (
  seq INTEGER PRIMARY KEY AUTOINCREMENT,
  state TEXT NOT NULL,             -- CLOSED | OPEN | LOCKED
  failures INTEGER NOT NULL,
  reason TEXT NOT NULL,
  at TEXT NOT NULL
);
"""


@dataclass(frozen=True)
class OrderView:
    client_order_id: str
    tenant: str
    account: str
    mode: TenantMode
    sheet: OrderSheet
    status: OrderStatus
    filled_quantity: Decimal
    filled_notional: Decimal  # exact sum of quantity x price over fills, order currency
    average_price: Decimal | None
    broker_order_id: str | None
    attempts: int
    late_fill: bool
    cancel_requested: bool
    anomalies: tuple[str, ...]
    vetoes: tuple[tuple[str, str], ...]
    events: int

    @property
    def remaining(self) -> Decimal:
        return max(self.sheet.quantity - self.filled_quantity, Decimal(0))


def _fold(
    coid: str, tenant: str, account: str, sheet: OrderSheet, rows: Iterable[tuple[str, str]]
) -> OrderView:
    status = OrderStatus.NEW
    filled = Decimal(0)
    notional = Decimal(0)
    broker_id: str | None = None
    attempts = 0
    late = False
    cancel_requested = False
    anomalies: list[str] = []
    vetoes: list[tuple[str, str]] = []
    n = 0
    for kind, payload_text in rows:
        n += 1
        p = json.loads(payload_text)
        if kind == "CREATED":
            status = OrderStatus.NEW
        elif kind == "VETOED":
            status = OrderStatus.VETOED
            vetoes = [(c, d) for c, d in p["vetoes"]]
        elif kind == "SUBMITTING":
            status = OrderStatus.SUBMITTING
            attempts = int(p["attempt"])
        elif kind in ("SEND_FAILED", "REQUEUED"):
            status = OrderStatus.NEW
        elif kind == "ACKNOWLEDGED":
            broker_id = p.get("broker_order_id") or broker_id
            if status in (OrderStatus.NEW, OrderStatus.SUBMITTING, OrderStatus.UNKNOWN):
                status = OrderStatus.PARTIAL if filled > 0 else OrderStatus.OPEN
        elif kind == "REJECTED":
            status = OrderStatus.REJECTED
        elif kind == "UNKNOWN":
            status = OrderStatus.UNKNOWN
        elif kind == "RECONCILED":
            broker_id = p["broker_order_id"]
            status = OrderStatus(p["status"])
        elif kind == "FILL":
            q, px = Decimal(p["quantity"]), Decimal(p["price"])
            filled += q
            notional += q * px
            late = late or bool(p["late"])
            if filled >= sheet.quantity:
                status = OrderStatus.FILLED
            elif status not in (
                OrderStatus.CANCELED,
                OrderStatus.EXPIRED,
                OrderStatus.CANCEL_PENDING,
            ):
                status = OrderStatus.PARTIAL
        elif kind == "CANCEL_REQUESTED":
            cancel_requested = True
            if status not in TERMINAL:
                status = OrderStatus.CANCEL_PENDING
        elif kind == "CANCEL_REJECTED":
            if status is OrderStatus.CANCEL_PENDING:
                status = OrderStatus.PARTIAL if filled > 0 else OrderStatus.OPEN
        elif kind == "CANCELED":
            if status is not OrderStatus.FILLED:
                status = OrderStatus.CANCELED
        elif kind == "EXPIRED":
            if status is not OrderStatus.FILLED:
                status = OrderStatus.EXPIRED
        elif kind == "ANOMALY":
            anomalies.append(p["detail"])
        elif kind == "NOT_FOUND":
            pass
        else:  # pragma: no cover - a new event kind must be folded explicitly
            raise LedgerTampered(f"unknown order event kind {kind}")
    return OrderView(
        client_order_id=coid,
        tenant=tenant,
        account=account,
        mode=sheet.mode,
        sheet=sheet,
        status=status,
        filled_quantity=filled,
        filled_notional=notional,
        average_price=(notional / filled).quantize(Decimal("0.000001")) if filled else None,
        broker_order_id=broker_id,
        attempts=attempts,
        late_fill=late,
        cancel_requested=cancel_requested,
        anomalies=tuple(anomalies),
        vetoes=tuple(vetoes),
        events=n,
    )


class OrderBook:
    """One mode's orders. The database file records its mode and refuses another mode's sheets."""

    def __init__(self, path: Path, mode: TenantMode) -> None:
        self.path = Path(path)
        self.mode = mode
        self.conn = connect(self.path)
        self.conn.executescript(_DDL)
        append_only(self.conn, "orders", "order_events", "receipts", "orphans", "breaker_events")
        with tx(self.conn):
            for key, value in (("schema_version", str(SCHEMA_VERSION)), ("mode", mode.value)):
                row = self.conn.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
                if row is None:
                    self.conn.execute("INSERT INTO meta VALUES (?,?)", (key, value))
                elif row[0] != value:
                    raise ModeIsolationError(f"{self.path} holds {key}={row[0]}, not {value}")

    def close(self) -> None:
        self.conn.close()

    # -- writes (call inside a transaction) -------------------------------------------------------

    def _append(self, coid: str, kind: str, payload: dict[str, Any], at: datetime) -> None:
        row = self.conn.execute(
            "SELECT hash FROM order_events ORDER BY seq DESC LIMIT 1"
        ).fetchone()
        prev = row[0] if row else GENESIS
        text = canonical_json(payload).decode()
        body = {"client_order_id": coid, "kind": kind, "payload": text, "occurred_at": _ts(at)}
        h = hashlib.sha256(prev.encode() + canonical_json(body)).hexdigest()
        self.conn.execute(
            "INSERT INTO order_events (client_order_id, kind, payload, occurred_at, prev_hash, hash)"
            " VALUES (?,?,?,?,?,?)",
            (coid, kind, text, _ts(at), prev, h),
        )

    def _outbox(self, coid: str, state: str, at: datetime, **cols: Any) -> None:
        sets = ", ".join(["state=?", "updated_at=?", *[f"{k}=?" for k in cols]])
        self.conn.execute(
            f"UPDATE outbox SET {sets} WHERE client_order_id=?",
            (state, _ts(at), *cols.values(), coid),
        )

    @staticmethod
    def _vetoes(decision: RiskDecision) -> list[list[str]]:
        return [[f.code.value, f.detail] for f in decision.vetoes]

    def register(self, sheet: OrderSheet, decision: RiskDecision, now: datetime) -> OrderView:
        if sheet.mode is not self.mode:
            raise ModeIsolationError(
                f"a {sheet.mode} sheet cannot enter the {self.mode} order book"
            )
        coid = sheet.client_order_id
        with tx(self.conn):
            if (
                self.conn.execute(
                    "SELECT 1 FROM orders WHERE client_order_id=?", (coid,)
                ).fetchone()
                is None
            ):
                self.conn.execute(
                    "INSERT INTO orders VALUES (?,?,?,?,?,?,?)",
                    (
                        coid,
                        sheet.tenant,
                        sheet.account,
                        sheet.mode.value,
                        canonical_json(sheet.body()).decode(),
                        sheet.digest,
                        _ts(now),
                    ),
                )
                self._append(
                    coid,
                    "CREATED",
                    {"decision_id": decision.decision_id, "sheet_digest": sheet.digest},
                    now,
                )
                if decision.allowed:
                    self.conn.execute(
                        "INSERT INTO outbox (client_order_id, state, next_at, updated_at) VALUES (?,?,?,?)",
                        (coid, "PENDING", _ts(now), _ts(now)),
                    )
                else:
                    self._append(
                        coid,
                        "VETOED",
                        {
                            "stage": "create",
                            "decision_id": decision.decision_id,
                            "vetoes": self._vetoes(decision),
                        },
                        now,
                    )
        view = self.view(coid, sheet.tenant)
        assert view is not None
        return view

    def claim(self, coid: str, now: datetime, decision_id: str) -> int | None:
        with tx(self.conn):
            cur = self.conn.execute(
                "UPDATE outbox SET state='CLAIMED', attempts=attempts+1, updated_at=?"
                " WHERE client_order_id=? AND state='PENDING'",
                (_ts(now), coid),
            )
            if cur.rowcount != 1:
                return None
            attempt = int(
                self.conn.execute(
                    "SELECT attempts FROM outbox WHERE client_order_id=?", (coid,)
                ).fetchone()[0]
            )
            self._append(coid, "SUBMITTING", {"attempt": attempt, "decision_id": decision_id}, now)
        return attempt

    def acknowledged(self, coid: str, broker_order_id: str, now: datetime) -> None:
        with tx(self.conn):
            self._append(
                coid, "ACKNOWLEDGED", {"broker_order_id": broker_order_id, "via": "submit"}, now
            )
            self._outbox(coid, "DONE", now)

    def rejected(self, coid: str, reason: str, now: datetime) -> None:
        with tx(self.conn):
            self._append(coid, "REJECTED", {"reason": reason}, now)
            self._outbox(coid, "DONE", now)

    def unknown(self, coid: str, error: str, now: datetime) -> None:
        with tx(self.conn):
            self._append(coid, "UNKNOWN", {"error": error}, now)
            self._outbox(coid, "AWAIT_RECONCILE", now, next_at=_ts(now))

    def send_failed(self, coid: str, error: str, now: datetime, retry_at: datetime | None) -> None:
        """The adapter proved nothing was sent. Retry later, or give up (``retry_at=None``)."""
        with tx(self.conn):
            if retry_at is None:
                self._append(coid, "REJECTED", {"reason": f"not sent: {error}; gave up"}, now)
                self._outbox(coid, "DONE", now)
            else:
                self._append(coid, "SEND_FAILED", {"error": error, "retry_at": _ts(retry_at)}, now)
                self._outbox(coid, "PENDING", now, next_at=_ts(retry_at))

    def veto(self, coid: str, decision: RiskDecision, now: datetime) -> None:
        with tx(self.conn):
            self._append(
                coid,
                "VETOED",
                {
                    "stage": decision.stage,
                    "decision_id": decision.decision_id,
                    "vetoes": self._vetoes(decision),
                },
                now,
            )
            self._outbox(coid, "DONE", now)

    def withdraw(self, coid: str, code: str, detail: str, stage: str, now: datetime) -> bool:
        """Stop an order that has not been claimed for sending. False if it is already in flight."""
        with tx(self.conn):
            cur = self.conn.execute(
                "UPDATE outbox SET state='DONE', updated_at=? WHERE client_order_id=? AND state='PENDING'",
                (_ts(now), coid),
            )
            if cur.rowcount != 1:
                return False
            self._append(coid, "VETOED", {"stage": stage, "vetoes": [[code, detail]]}, now)
        return True

    def not_found(self, coid: str, now: datetime, retry_at: datetime) -> int:
        with tx(self.conn):
            self.conn.execute(
                "UPDATE outbox SET not_found=not_found+1, next_at=?, updated_at=? WHERE client_order_id=?",
                (_ts(retry_at), _ts(now), coid),
            )
            n = int(
                self.conn.execute(
                    "SELECT not_found FROM outbox WHERE client_order_id=?", (coid,)
                ).fetchone()[0]
            )
            self._append(coid, "NOT_FOUND", {"count": n}, now)
        return n

    def retry_lookup(self, coid: str, now: datetime, at: datetime) -> None:
        with tx(self.conn):
            self._outbox(coid, "AWAIT_RECONCILE", now, next_at=_ts(at))

    def requeue(self, coid: str, now: datetime) -> None:
        with tx(self.conn):
            self._append(
                coid,
                "REQUEUED",
                {"reason": "broker has no such order; resend with the same id"},
                now,
            )
            self._outbox(coid, "PENDING", now, next_at=_ts(now), not_found=0)

    def close_unsent(self, coid: str, reason: str, now: datetime) -> None:
        with tx(self.conn):
            self._append(coid, "CANCELED", {"reason": reason, "via": "local"}, now)
            self._outbox(coid, "DONE", now)

    def reconciled(self, coid: str, state: BrokerOrderState, now: datetime) -> list[str]:
        notes: list[str] = []
        with tx(self.conn):
            for f in state.fills:
                notes += self._apply_fill(coid, f, now, via="lookup")
            self._append(
                coid,
                "RECONCILED",
                {
                    "broker_order_id": state.broker_order_id,
                    "status": state.status.value,
                    "filled_quantity": str(state.filled_quantity),
                },
                now,
            )
            self._outbox(coid, "DONE", now)
        return notes

    def cancel_requested(self, coid: str, now: datetime) -> None:
        with tx(self.conn):
            self._append(coid, "CANCEL_REQUESTED", {}, now)

    def recover(self, now: datetime) -> list[str]:
        """After a restart: anything claimed but not resolved may have reached the broker."""
        rows = [
            r[0]
            for r in self.conn.execute("SELECT client_order_id FROM outbox WHERE state='CLAIMED'")
        ]
        for coid in rows:
            self.unknown(coid, "process stopped during submission", now)
        return rows

    def _apply_fill(self, coid: str, ev: BrokerEvent, now: datetime, via: str) -> list[str]:
        key = f"exec:{ev.exec_id}"
        if self.conn.execute("SELECT 1 FROM receipts WHERE dedup_key=?", (key,)).fetchone():
            return []
        self.conn.execute("INSERT INTO receipts VALUES (?,?,?)", (key, coid, _ts(now)))
        before = self._view_unlocked(coid)
        assert before is not None and ev.quantity is not None and ev.price is not None
        late = before.status in (OrderStatus.CANCELED, OrderStatus.EXPIRED)
        self._append(
            coid,
            "FILL",
            {
                "exec_id": ev.exec_id,
                "quantity": str(ev.quantity),
                "price": str(ev.price),
                "executed_at": _ts(ev.at),
                "late": late,
                "via": via,
            },
            now,
        )
        notes = ["late fill"] if late else []
        if before.filled_quantity + ev.quantity > before.sheet.quantity:
            self._append(
                coid, "ANOMALY", {"detail": "overfill: fills exceed the order quantity"}, now
            )
            notes.append("anomaly: overfill")
        if before.status in (OrderStatus.VETOED, OrderStatus.REJECTED) or (
            before.status is OrderStatus.NEW and before.attempts == 0
        ):
            self._append(
                coid, "ANOMALY", {"detail": f"fill for an order that was {before.status}"}, now
            )
            notes.append("anomaly: fill for an order never accepted")
        return notes

    def apply(self, ev: BrokerEvent, now: datetime) -> list[str]:
        """Apply one broker event. Returns [] when applied normally, ["duplicate"] for a
        re-delivery, ["orphan"] for an order this book does not hold, or notes such as
        "late fill" and "anomaly: ..."."""
        key = f"exec:{ev.exec_id}" if ev.kind == "FILL" and ev.exec_id else f"evt:{ev.event_id}"
        with tx(self.conn):
            if self.conn.execute("SELECT 1 FROM receipts WHERE dedup_key=?", (key,)).fetchone():
                return ["duplicate"]
            known = self.conn.execute(
                "SELECT 1 FROM orders WHERE client_order_id=?", (ev.client_order_id,)
            ).fetchone()
            if not known:
                cur = self.conn.execute(
                    "INSERT OR IGNORE INTO orphans (dedup_key, client_order_id, event, received_at) VALUES (?,?,?,?)",
                    (
                        key,
                        ev.client_order_id,
                        json.dumps(_event_dict(ev), sort_keys=True),
                        _ts(now),
                    ),
                )
                return ["orphan"] if cur.rowcount else ["duplicate"]
            coid = ev.client_order_id
            if ev.kind == "FILL":
                return self._apply_fill(coid, ev, now, via="event")
            self.conn.execute("INSERT INTO receipts VALUES (?,?,?)", (key, coid, _ts(now)))
            if ev.kind == "ACK":
                self._append(coid, "ACKNOWLEDGED", {"broker_order_id": None, "via": "event"}, now)
                self.conn.execute(
                    "UPDATE outbox SET state='DONE', updated_at=? WHERE client_order_id=? AND state='AWAIT_RECONCILE'",
                    (_ts(now), coid),
                )
            elif ev.kind in ("CANCELED", "EXPIRED", "REJECTED", "CANCEL_REJECTED"):
                self._append(coid, ev.kind, {"reason": ev.reason, "via": "event"}, now)
            else:
                self._append(
                    coid, "ANOMALY", {"detail": f"unrecognized broker event {ev.kind}"}, now
                )
                return ["anomaly: unrecognized event"]
        return []

    # -- reads ----------------------------------------------------------------------------------

    def _view_unlocked(self, coid: str) -> OrderView | None:
        r = self.conn.execute(
            "SELECT tenant, account, sheet FROM orders WHERE client_order_id=?", (coid,)
        ).fetchone()
        if r is None:
            return None
        sheet = OrderSheet.from_body(json.loads(r[2]))
        rows = self.conn.execute(
            "SELECT kind, payload FROM order_events WHERE client_order_id=? ORDER BY seq", (coid,)
        ).fetchall()
        return _fold(coid, r[0], r[1], sheet, rows)

    def view(self, coid: str, tenant: str) -> OrderView | None:
        """None when the order does not exist *or* belongs to another tenant (no existence oracle)."""
        v = self._view_unlocked(coid)
        return v if v is not None and v.tenant == tenant else None

    def views(self, tenant: str) -> list[OrderView]:
        ids = [
            r[0]
            for r in self.conn.execute(
                "SELECT client_order_id FROM orders WHERE tenant=? ORDER BY rowid", (tenant,)
            )
        ]
        return [v for v in (self._view_unlocked(i) for i in ids) if v is not None]

    def sheet(self, coid: str) -> OrderSheet:
        r = self.conn.execute(
            "SELECT sheet FROM orders WHERE client_order_id=?", (coid,)
        ).fetchone()
        return OrderSheet.from_body(json.loads(r[0]))

    def due(self, now: datetime) -> list[str]:
        return [
            r[0]
            for r in self.conn.execute(
                "SELECT client_order_id FROM outbox WHERE state='PENDING' AND next_at<=? ORDER BY rowid",
                (_ts(now),),
            )
        ]

    def awaiting(self, now: datetime) -> list[str]:
        return [
            r[0]
            for r in self.conn.execute(
                "SELECT client_order_id FROM outbox WHERE state='AWAIT_RECONCILE' AND next_at<=? ORDER BY rowid",
                (_ts(now),),
            )
        ]

    def pending_for(self, tenant: str) -> list[str]:
        return [
            r[0]
            for r in self.conn.execute(
                "SELECT o.client_order_id FROM outbox o JOIN orders d USING (client_order_id)"
                " WHERE d.tenant=? AND o.state='PENDING' ORDER BY o.rowid",
                (tenant,),
            )
        ]

    def outbox_state(self, coid: str) -> str | None:
        r = self.conn.execute(
            "SELECT state FROM outbox WHERE client_order_id=?", (coid,)
        ).fetchone()
        return r[0] if r else None

    def orphans(self) -> int:
        return int(self.conn.execute("SELECT COUNT(*) FROM orphans").fetchone()[0])

    def reserved(
        self, tenant: str, account: str, exclude: str | None = None
    ) -> tuple[dict[str, Decimal], dict[str, Decimal]]:
        """Cash (by currency) held for open buys, and quantity (by instrument) held for open sells,
        so the account facts can report what is actually available. ``exclude`` leaves out the
        order being evaluated, which must not count its own reservation against itself."""
        cash: dict[str, Decimal] = {}
        qty: dict[str, Decimal] = {}
        for v in self.views(tenant):
            if v.client_order_id == exclude:
                continue
            if v.account != account or v.status not in CAN_STILL_FILL | {OrderStatus.NEW}:
                continue
            s = v.sheet
            if s.side == "BUY":
                px = (
                    s.limit_price
                    if s.order_type is OrderType.LIMIT and s.limit_price
                    else s.reference_price
                )
                cash[s.currency] = cash.get(s.currency, Decimal(0)) + v.remaining * px
            else:
                qty[s.instrument_id] = qty.get(s.instrument_id, Decimal(0)) + v.remaining
        return cash, qty

    def verify_chain(self) -> int:
        prev = GENESIS
        n = 0
        for coid, kind, payload, at, p, h in self.conn.execute(
            "SELECT client_order_id, kind, payload, occurred_at, prev_hash, hash FROM order_events ORDER BY seq"
        ):
            body = {"client_order_id": coid, "kind": kind, "payload": payload, "occurred_at": at}
            if p != prev or hashlib.sha256(prev.encode() + canonical_json(body)).hexdigest() != h:
                raise LedgerTampered(f"order event chain breaks at event {n + 1}")
            prev = h
            n += 1
        return n


def _event_dict(ev: BrokerEvent) -> dict[str, Any]:
    return {
        "event_id": ev.event_id,
        "client_order_id": ev.client_order_id,
        "kind": ev.kind,
        "at": _ts(ev.at),
        "exec_id": ev.exec_id,
        "quantity": None if ev.quantity is None else str(ev.quantity),
        "price": None if ev.price is None else str(ev.price),
        "reason": ev.reason,
    }


# -- circuit breaker --------------------------------------------------------------------------


@dataclass(frozen=True)
class BreakerPolicy:
    failure_threshold: int = 3
    cooldown: timedelta = timedelta(minutes=5)


class CircuitBreaker:
    """Stops submissions after repeated transport failures (re-tries after a cooldown) and locks
    them after an integrity anomaly (only an operator reset reopens). Lookups stay allowed so
    unknown orders can still be reconciled. State is a fold over an append-only table, so it
    survives a restart."""

    def __init__(self, book: OrderBook, policy: BreakerPolicy | None = None) -> None:
        self.conn = book.conn
        self.policy = policy or BreakerPolicy()

    def _last(self) -> tuple[str, int, datetime] | None:
        r = self.conn.execute(
            "SELECT state, failures, at FROM breaker_events ORDER BY seq DESC LIMIT 1"
        ).fetchone()
        return (r[0], int(r[1]), datetime.fromisoformat(r[2])) if r else None

    def state(self, now: datetime) -> str:
        last = self._last()
        if last is None:
            return "CLOSED"
        st, _, at = last
        if st == "OPEN" and now - at >= self.policy.cooldown:
            return "HALF_OPEN"
        return st

    def allows_submit(self, now: datetime) -> bool:
        return self.state(now) in ("CLOSED", "HALF_OPEN")

    def _record(self, state: str, failures: int, reason: str, now: datetime) -> None:
        with tx(self.conn):
            self.conn.execute(
                "INSERT INTO breaker_events (state, failures, reason, at) VALUES (?,?,?,?)",
                (state, failures, reason, _ts(now)),
            )

    def failure(self, now: datetime, reason: str) -> None:
        st = self.state(now)
        if st == "LOCKED":
            return
        last = self._last()
        n = (last[1] if last else 0) + 1
        if st == "HALF_OPEN" or n >= self.policy.failure_threshold:
            self._record("OPEN", max(n, self.policy.failure_threshold), reason, now)
        else:
            self._record("CLOSED", n, reason, now)

    def success(self, now: datetime) -> None:
        last = self._last()
        if self.state(now) == "LOCKED":
            return
        if last is not None and (last[0] != "CLOSED" or last[1] != 0):
            self._record("CLOSED", 0, "submission succeeded", now)

    def lock(self, now: datetime, reason: str) -> None:
        self._record("LOCKED", self.policy.failure_threshold, reason, now)

    def reset(self, actor: str, now: datetime) -> None:
        self._record("CLOSED", 0, f"reset by {actor}", now)


# -- dispatcher -------------------------------------------------------------------------------


@dataclass(frozen=True)
class ExternalFacts:
    """What the dispatcher cannot know itself: current market data and the account's state."""

    market: MarketFacts
    account: AccountFacts
    consent_rule_version: int | None = None
    consent_expires_at: datetime | None = None


FactsProvider = Callable[[OrderSheet, datetime], ExternalFacts]


@dataclass(frozen=True)
class Outcome:
    client_order_id: str
    result: str
    detail: str = ""


@dataclass(frozen=True)
class PauseReceipt:
    tenant: str
    paused_at: datetime
    withheld: tuple[str, ...]  # queued orders stopped before sending
    still_open: tuple[str, ...]  # orders already at the broker that may still fill


@dataclass
class Dispatcher:
    book: OrderBook
    broker: BrokerAdapter
    risk: RiskService
    gate: SubmitGate
    approvals: ApprovalBook
    modes: TenantModeBook
    facts: FactsProvider
    deployment: DeploymentControls = field(default_factory=DeploymentControls)
    authorization: OperatorAuthorization | None = None
    operator_keys: tuple[str, ...] = ()
    breaker_policy: BreakerPolicy = field(default_factory=BreakerPolicy)
    max_send_attempts: int = 5
    not_found_required: int = 2
    not_found_spacing: timedelta = timedelta(seconds=30)
    hooks: dict[str, Callable[[OrderSheet], None]] = field(default_factory=dict)

    def __post_init__(self) -> None:
        self.breaker = CircuitBreaker(self.book, self.breaker_policy)

    def _hook(self, name: str, sheet: OrderSheet) -> None:
        h = self.hooks.get(name)
        if h is not None:
            h(sheet)

    def risk_facts(self, sheet: OrderSheet, now: datetime) -> RiskFacts:
        ext = self.facts(sheet, now)
        ctl = self.gate.state(sheet.tenant)
        appr = self.approvals.current(sheet.digest, sheet.tenant)
        return RiskFacts(
            mode=self.modes.mode(sheet.tenant),
            market=ext.market,
            account=ext.account,
            controls=ControlFacts(
                paused=ctl.paused,
                kill_switch=ctl.kill_switch,
                circuit_open=not self.breaker.allows_submit(now),
            ),
            authority=AuthorityFacts(
                consent_rule_version=ext.consent_rule_version,
                consent_expires_at=ext.consent_expires_at,
                approval=appr,
                step_up=self.approvals.step_up(appr.step_up_id) if appr else None,
            ),
            live=LiveFacts(
                broker=self.broker.capabilities,
                deployment=self.deployment,
                authorization=self.authorization,
                operator_keys=self.operator_keys,
            ),
        )

    def create(self, sheet: OrderSheet, now: datetime) -> OrderView:
        existing = self.book.view(sheet.client_order_id, sheet.tenant)
        if existing is not None:
            return existing
        decision = self.risk.check(sheet, self.risk_facts(sheet, now), stage="create", now=now)
        return self.book.register(sheet, decision, now)

    def dispatch(self, now: datetime) -> list[Outcome]:
        return [self._dispatch_one(coid, now) for coid in self.book.due(now)]

    def _dispatch_one(self, coid: str, now: datetime) -> Outcome:
        sheet = self.book.sheet(coid)
        if not self.breaker.allows_submit(now):
            return Outcome(coid, "DEFERRED", f"circuit {self.breaker.state(now)}")
        decision = self.risk.check(sheet, self.risk_facts(sheet, now), stage="dispatch", now=now)
        if not decision.allowed:
            self.book.veto(coid, decision, now)
            return Outcome(coid, "VETOED", ",".join(decision.codes))
        self._hook("before_gate", sheet)
        try:
            with self.gate.submission(sheet.tenant):
                attempt = self.book.claim(coid, now, decision.decision_id)
                if attempt is None:
                    return Outcome(coid, "SKIPPED", "claimed by another dispatcher")
                try:
                    ack = self.broker.submit(SubmitRequest.from_sheet(sheet))
                except BrokerUnavailable as e:
                    retry = (
                        None
                        if attempt >= self.max_send_attempts
                        else now + timedelta(seconds=min(2**attempt, 300))
                    )
                    self.book.send_failed(coid, str(e), now, retry)
                    self.breaker.failure(now, f"unavailable: {e}")
                    return Outcome(coid, "NOT_SENT", str(e))
                except BrokerRejected as e:
                    self.book.rejected(coid, e.reason, now)
                    self.breaker.success(now)
                    return Outcome(coid, "REJECTED", e.reason)
                except ScopeError as e:
                    self.book.rejected(coid, f"scope: {e}", now)
                    self.breaker.lock(now, f"scope error reached the adapter: {e}")
                    return Outcome(coid, "REJECTED", str(e))
                except BrokerTimeout as e:
                    self.book.unknown(coid, str(e), now)
                    self.breaker.failure(now, f"timeout: {e}")
                    return Outcome(coid, "UNKNOWN", str(e))
                except Exception as e:  # an adapter bug: we cannot know whether it was sent
                    self.book.unknown(coid, f"{type(e).__name__}: {e}", now)
                    self.breaker.failure(now, f"adapter error: {type(e).__name__}")
                    return Outcome(coid, "UNKNOWN", type(e).__name__)
                self._hook("after_submit", sheet)
                self.book.acknowledged(coid, ack.broker_order_id, now)
                self.breaker.success(now)
                return Outcome(coid, "SENT", ack.broker_order_id)
        except SubmissionBlocked as b:
            self.book.withdraw(
                coid, b.reason, "blocked at the submit boundary", "submit-boundary", now
            )
            return Outcome(coid, "VETOED", b.reason)

    def reconcile(self, now: datetime) -> list[Outcome]:
        out = []
        for coid in self.book.awaiting(now):
            try:
                state = self.broker.lookup(coid)
            except (
                BrokerTimeout
            ) as e:  # a lookup that times out is retried, never counted as absent
                self.book.retry_lookup(coid, now, now + self.not_found_spacing)
                out.append(Outcome(coid, "UNRESOLVED", str(e)))
                continue
            if state is not None:
                notes = self.book.reconciled(coid, state, now)
                if any(n.startswith("anomaly") for n in notes):
                    self.breaker.lock(now, f"{coid}: {'; '.join(notes)}")
                out.append(Outcome(coid, "RECONCILED", state.status.value))
                continue
            n = self.book.not_found(coid, now, now + self.not_found_spacing)
            if n < self.not_found_required:
                out.append(Outcome(coid, "NOT_FOUND", f"{n}/{self.not_found_required}"))
                continue
            sheet = self.book.sheet(coid)
            view = self.book.view(coid, sheet.tenant)
            if view is not None and view.cancel_requested:
                self.book.close_unsent(coid, "not at the broker and cancelled by the user", now)
                out.append(Outcome(coid, "CANCELED", "never reached the broker"))
            else:
                self.book.requeue(coid, now)
                out.append(Outcome(coid, "REQUEUED", "resend with the same client order id"))
        return out

    def recover(self, now: datetime) -> list[Outcome]:
        self.book.recover(now)
        return self.reconcile(now)

    def ingest(self, events: Iterable[BrokerEvent], now: datetime) -> dict[str, int]:
        counts = {"applied": 0, "duplicate": 0, "orphan": 0, "late": 0, "anomaly": 0}
        for ev in events:
            notes = self.book.apply(ev, now)
            if not notes:
                counts["applied"] += 1
            for n in notes:
                if n == "duplicate":
                    counts["duplicate"] += 1
                elif n == "orphan":
                    counts["orphan"] += 1
                    self.breaker.lock(
                        now,
                        f"broker event for an order this system did not create: {ev.client_order_id}",
                    )
                elif n == "late fill":
                    counts["applied"] += 1
                    counts["late"] += 1
                elif n.startswith("anomaly"):
                    counts["anomaly"] += 1
                    self.breaker.lock(now, f"{ev.client_order_id}: {n}")
        return counts

    def cancel(self, coid: str, tenant: str, now: datetime) -> OrderView | None:
        view = self.book.view(coid, tenant)
        if view is None or view.status in TERMINAL:
            return view
        if self.book.withdraw(coid, "CANCELED_BY_USER", "stopped before sending", "cancel", now):
            return self.book.view(coid, tenant)
        self.book.cancel_requested(coid, now)
        try:
            ev = self.broker.cancel(coid, now)
        except BrokerTimeout:
            return self.book.view(coid, tenant)  # stays CANCEL_PENDING; events or lookup resolve it
        self.ingest([ev], now)
        return self.book.view(coid, tenant)

    def pause(self, tenant: str, actor: str, now: datetime) -> PauseReceipt:
        self.gate.pause(tenant, actor, now)  # returns only after any in-flight submission ends
        withheld = tuple(
            coid
            for coid in self.book.pending_for(tenant)
            if self.book.withdraw(coid, "PAUSED", "paused before sending", "pause", now)
        )
        still_open = tuple(
            v.client_order_id for v in self.book.views(tenant) if v.status in CAN_STILL_FILL
        )
        return PauseReceipt(tenant, now, withheld, still_open)
