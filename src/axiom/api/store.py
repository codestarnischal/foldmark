"""Product state for the Practice demo: users, email codes, sessions, rule drafts, demo clock,
Practice-run drafts and Ask receipts.

Financial events live in the execution ledger (``axiom.execution.ledger``), never here.

Receipts are append-only (database triggers refuse UPDATE and DELETE) and content-addressed: the
id is a digest of the owner, kind and canonical body, and every read re-checks the body's digest.

Email codes are single use, expire, allow a bounded number of attempts and sends, and are stored
only as an HMAC-SHA256 verifier keyed by a per-installation secret. Session tokens are random and
stored only as SHA-256 digests. The local mailbox is a demo dependency (refused in production by
``Settings.validate``).
"""

from __future__ import annotations

import hashlib
import hmac
import json
import re
import secrets
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

DDL = """
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS users (
    user_id TEXT PRIMARY KEY, email TEXT NOT NULL UNIQUE, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS login_codes (
    code_id TEXT PRIMARY KEY, email TEXT NOT NULL, verifier TEXT NOT NULL, created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL, attempts INTEGER NOT NULL DEFAULT 0, used INTEGER NOT NULL DEFAULT 0);
CREATE INDEX IF NOT EXISTS codes_by_email ON login_codes (email, created_at);
CREATE TABLE IF NOT EXISTS sessions (
    token_digest TEXT PRIMARY KEY, user_id TEXT NOT NULL, created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL, revoked INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS mailbox (
    message_id INTEGER PRIMARY KEY AUTOINCREMENT, email TEXT NOT NULL, subject TEXT NOT NULL,
    body TEXT NOT NULL, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS rule_drafts (
    draft_id TEXT PRIMARY KEY, user_id TEXT NOT NULL, rule_id TEXT NOT NULL, payload TEXT NOT NULL,
    created_at TEXT NOT NULL, status TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS demo_clock (user_id TEXT PRIMARY KEY, session_index INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS autoplay (
    user_id TEXT PRIMARY KEY, enabled INTEGER NOT NULL, interval_seconds INTEGER NOT NULL,
    next_at REAL, updated_at TEXT NOT NULL, stopped_reason TEXT);
CREATE TABLE IF NOT EXISTS receipts (
    receipt_id TEXT PRIMARY KEY, user_id TEXT NOT NULL, kind TEXT NOT NULL, body TEXT NOT NULL,
    body_sha256 TEXT NOT NULL, created_at TEXT NOT NULL);
CREATE TRIGGER IF NOT EXISTS receipts_append_only_update BEFORE UPDATE ON receipts
BEGIN SELECT RAISE(ABORT, 'receipts are append-only'); END;
CREATE TRIGGER IF NOT EXISTS receipts_append_only_delete BEFORE DELETE ON receipts
BEGIN SELECT RAISE(ABORT, 'receipts are append-only'); END;
CREATE TABLE IF NOT EXISTS practice_runs (
    run_id TEXT PRIMARY KEY, user_id TEXT NOT NULL, rule_id TEXT NOT NULL,
    rule_version INTEGER NOT NULL, start_session INTEGER NOT NULL, sessions INTEGER NOT NULL,
    schedule TEXT NOT NULL, status TEXT NOT NULL, created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
    result TEXT);
CREATE TABLE IF NOT EXISTS incident_events (
    seq INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT NOT NULL CHECK (kind IN ('OPEN', 'CLEAR')),
    at TEXT NOT NULL, actor TEXT NOT NULL, reason TEXT NOT NULL, effects TEXT NOT NULL);
CREATE TRIGGER IF NOT EXISTS incident_events_append_only_update BEFORE UPDATE ON incident_events
BEGIN SELECT RAISE(ABORT, 'incident events are append-only'); END;
CREATE TRIGGER IF NOT EXISTS incident_events_append_only_delete BEFORE DELETE ON incident_events
BEGIN SELECT RAISE(ABORT, 'incident events are append-only'); END;
"""

EMAIL_RE = re.compile(r"^[^@\s]{1,64}@[^@\s]{1,255}\.[^@\s]{2,63}$")


class AuthError(Exception):
    def __init__(self, code: str, message: str, status: int = 400) -> None:
        super().__init__(message)
        self.code = code
        self.status = status


def _now() -> datetime:
    return datetime.now(UTC)


def _iso(t: datetime) -> str:
    return t.astimezone(UTC).isoformat()


def normalize_email(email: str) -> str:
    e = email.strip().lower()
    if not EMAIL_RE.match(e):
        raise AuthError("INVALID_EMAIL", "enter a valid email address")
    return e


class ProductStore:
    def __init__(self, path: Path, *, code_ttl: int, max_attempts: int, max_sends_per_hour: int,
                 session_ttl: int, mailbox: str, clock: Any = _now) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(path, isolation_level=None, check_same_thread=False)
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.executescript(DDL)
        cols = {r[1] for r in self.conn.execute("PRAGMA table_info(mailbox)")}
        if "ticket_digest" not in cols:  # databases created before inbox tickets
            self.conn.execute("ALTER TABLE mailbox ADD COLUMN ticket_digest TEXT")
        self.code_ttl, self.max_attempts, self.max_sends = code_ttl, max_attempts, max_sends_per_hour
        self.session_ttl, self.mailbox = session_ttl, mailbox
        self.clock = clock
        row = self.conn.execute("SELECT value FROM meta WHERE key='verifier_secret'").fetchone()
        if row is None:  # per-installation secret for the local demo (a hosted pilot needs a KMS)
            self.conn.execute("INSERT INTO meta VALUES ('verifier_secret', ?)", (secrets.token_hex(32),))
            row = self.conn.execute("SELECT value FROM meta WHERE key='verifier_secret'").fetchone()
        self._secret = bytes.fromhex(row[0])

    def close(self) -> None:
        self.conn.close()

    @contextmanager
    def _tx(self) -> Iterator[sqlite3.Connection]:
        self.conn.execute("BEGIN IMMEDIATE")
        try:
            yield self.conn
            self.conn.execute("COMMIT")
        except BaseException:
            self.conn.execute("ROLLBACK")
            raise

    def _verifier(self, code_id: str, email: str, code: str) -> str:
        return hmac.new(self._secret, f"{code_id}:{email}:{code}".encode(), hashlib.sha256).hexdigest()

    # -- email codes ---------------------------------------------------------------------------
    def request_code(self, email: str) -> str | None:
        """Issue a code. The response never reveals whether an account exists.

        With the local demo mailbox, returns a random ticket: the demo inbox shows a message only
        to a caller presenting the ticket of the request that produced it, so knowing someone's
        email address is not enough to read their code."""
        e = normalize_email(email)
        now = self.clock()
        with self._tx() as c:
            sent = c.execute("SELECT COUNT(*) FROM login_codes WHERE email=? AND created_at>?",
                             (e, _iso(now - timedelta(hours=1)))).fetchone()[0]
            if sent >= self.max_sends:
                raise AuthError("RATE_LIMITED", "too many codes requested; try again later", 429)
            c.execute("UPDATE login_codes SET used=1 WHERE email=? AND used=0", (e,))  # supersede
            code = f"{secrets.randbelow(10**6):06d}"
            code_id = secrets.token_hex(8)
            c.execute("INSERT INTO login_codes VALUES (?,?,?,?,?,0,0)",
                      (code_id, e, self._verifier(code_id, e, code), _iso(now),
                       _iso(now + timedelta(seconds=self.code_ttl))))
            if self.mailbox != "local":
                return None
            ticket = secrets.token_urlsafe(18)
            c.execute("INSERT INTO mailbox (email, subject, body, created_at, ticket_digest) VALUES (?,?,?,?,?)",
                      (e, "Your Foldmark code", f"Your Foldmark sign-in code is {code}. "
                       f"It expires in {self.code_ttl // 60} minutes.", _iso(now),
                       hashlib.sha256(ticket.encode()).hexdigest()))
            return ticket

    def verify_code(self, email: str, code: str) -> tuple[str, str, bool]:
        """Return (session_token, user_id, created_new_user). Single use; bounded attempts.

        The attempt counter is committed even when the code is wrong (the error is raised only
        after the transaction commits), so retries cannot exceed ``max_attempts``.
        """
        e = normalize_email(email)
        code = code.strip()
        now = self.clock()
        result: tuple[str, str, bool] | None = None
        with self._tx() as c:
            row = c.execute("SELECT code_id, verifier, expires_at, attempts FROM login_codes "
                            "WHERE email=? AND used=0 ORDER BY created_at DESC LIMIT 1", (e,)).fetchone()
            if row is not None:
                code_id, verifier, expires_at, attempts = row
                if datetime.fromisoformat(expires_at) <= now or attempts >= self.max_attempts:
                    c.execute("UPDATE login_codes SET used=1 WHERE code_id=?", (code_id,))
                else:
                    ok = re.fullmatch(r"\d{6}", code) is not None and hmac.compare_digest(
                        verifier, self._verifier(code_id, e, code))
                    spent = ok or attempts + 1 >= self.max_attempts
                    c.execute("UPDATE login_codes SET attempts=attempts+1, used=? WHERE code_id=?",
                              (1 if spent else 0, code_id))
                    if ok:
                        u = c.execute("SELECT user_id FROM users WHERE email=?", (e,)).fetchone()
                        created = u is None
                        user_id = f"u_{secrets.token_hex(8)}" if created else str(u[0])
                        if created:
                            c.execute("INSERT INTO users VALUES (?,?,?)", (user_id, e, _iso(now)))
                        token = secrets.token_urlsafe(32)
                        c.execute("INSERT INTO sessions VALUES (?,?,?,?,0)",
                                  (hashlib.sha256(token.encode()).hexdigest(), user_id, _iso(now),
                                   _iso(now + timedelta(seconds=self.session_ttl))))
                        result = (token, user_id, created)
        if result is None:
            raise AuthError("INVALID_OR_EXPIRED_CODE", "that code is not valid; request a new one", 401)
        return result

    def session_user(self, token: str) -> str:
        row = self.conn.execute("SELECT user_id, expires_at, revoked FROM sessions WHERE token_digest=?",
                                (hashlib.sha256(token.encode()).hexdigest(),)).fetchone()
        if row is None or row[2] or datetime.fromisoformat(row[1]) <= self.clock():
            raise AuthError("UNAUTHENTICATED", "sign in again", 401)
        return str(row[0])

    def logout(self, token: str) -> None:
        self.conn.execute("UPDATE sessions SET revoked=1 WHERE token_digest=?",
                          (hashlib.sha256(token.encode()).hexdigest(),))

    def user_email(self, user_id: str) -> str:
        row = self.conn.execute("SELECT email FROM users WHERE user_id=?", (user_id,)).fetchone()
        return str(row[0]) if row else ""

    def mailbox_latest(self, email: str, ticket: str) -> dict[str, str] | None:
        if self.mailbox != "local":
            return None
        digest = hashlib.sha256(ticket.encode()).hexdigest()
        row = self.conn.execute("SELECT subject, body, created_at FROM mailbox WHERE email=? AND ticket_digest=? "
                                "ORDER BY message_id DESC LIMIT 1", (normalize_email(email), digest)).fetchone()
        return None if row is None else {"subject": row[0], "body": row[1], "created_at": row[2]}

    # -- rule drafts (never change account state) ----------------------------------------------
    def save_draft(self, user_id: str, rule_id: str, payload: dict[str, Any]) -> str:
        """Idempotent: the same user, rule and content always yield the same draft id."""
        body = json.dumps(payload, sort_keys=True)
        draft_id = "draft-" + hashlib.sha256(f"{user_id}|{rule_id}|{body}".encode()).hexdigest()[:12]
        self.conn.execute("INSERT OR IGNORE INTO rule_drafts VALUES (?,?,?,?,?,?)",
                          (draft_id, user_id, rule_id, body, _iso(self.clock()), "DRAFT"))
        return draft_id

    def get_draft(self, user_id: str, draft_id: str) -> dict[str, Any]:
        row = self.conn.execute("SELECT rule_id, payload, status FROM rule_drafts WHERE draft_id=? AND user_id=?",
                                (draft_id, user_id)).fetchone()
        if row is None:  # another user's draft is indistinguishable from a missing one
            raise AuthError("NOT_FOUND", "no such draft", 404)
        return {"draft_id": draft_id, "rule_id": row[0], "params": json.loads(row[1]), "status": row[2]}

    def mark_draft(self, draft_id: str, status: str) -> None:
        self.conn.execute("UPDATE rule_drafts SET status=? WHERE draft_id=?", (status, draft_id))

    # -- demo clock (simulated market session for this user's Practice account) ----------------
    def clock_session(self, user_id: str) -> int | None:
        row = self.conn.execute("SELECT session_index FROM demo_clock WHERE user_id=?", (user_id,)).fetchone()
        return None if row is None else int(row[0])

    def set_clock(self, user_id: str, session_index: int) -> None:
        self.conn.execute("INSERT INTO demo_clock VALUES (?,?) ON CONFLICT(user_id) DO UPDATE SET "
                          "session_index=excluded.session_index", (user_id, session_index))

    def clocks(self) -> list[tuple[str, int]]:
        return [(u, int(s)) for u, s in self.conn.execute("SELECT user_id, session_index FROM demo_clock "
                                                          "ORDER BY user_id")]

    # -- autoplay (the background worker advances this user's demo clock on a timer) ------------
    def set_autoplay(self, user_id: str, enabled: bool, interval: int, next_at: float | None,
                     reason: str | None = None) -> None:
        self.conn.execute(
            "INSERT INTO autoplay VALUES (?,?,?,?,?,?) ON CONFLICT(user_id) DO UPDATE SET "
            "enabled=excluded.enabled, interval_seconds=excluded.interval_seconds, next_at=excluded.next_at, "
            "updated_at=excluded.updated_at, stopped_reason=excluded.stopped_reason",
            (user_id, int(enabled), interval, next_at, _iso(self.clock()), reason))

    def autoplay(self, user_id: str) -> dict[str, Any]:
        r = self.conn.execute("SELECT enabled, interval_seconds, next_at, updated_at, stopped_reason FROM autoplay "
                              "WHERE user_id=?", (user_id,)).fetchone()
        if r is None:
            return {"enabled": False, "interval_seconds": None, "next_at": None, "updated_at": None,
                    "stopped_reason": None}
        return {"enabled": bool(r[0]), "interval_seconds": r[1], "next_at": r[2], "updated_at": r[3],
                "stopped_reason": r[4]}

    def autoplay_due(self, now: float) -> list[tuple[str, int]]:
        return [(u, int(i)) for u, i in self.conn.execute(
            "SELECT user_id, interval_seconds FROM autoplay WHERE enabled=1 AND next_at<=? ORDER BY user_id",
            (now,))]

    def stop_all_autoplay(self, reason: str) -> None:
        self.conn.execute("UPDATE autoplay SET enabled=0, next_at=NULL, stopped_reason=? WHERE enabled=1",
                          (reason,))

    # -- incident shutdown (operator only; append-only log) ------------------------------------
    def incident(self) -> dict[str, Any] | None:
        """The open incident, or None. The latest event decides: OPEN means shut down."""
        row = self.conn.execute("SELECT seq, kind, at, actor, reason FROM incident_events "
                                "ORDER BY seq DESC LIMIT 1").fetchone()
        if row is None or row[1] != "OPEN":
            return None
        return {"seq": row[0], "opened_at": row[2], "actor": row[3], "reason": row[4]}

    def incident_log(self) -> list[dict[str, Any]]:
        return [{"seq": r[0], "kind": r[1], "at": r[2], "actor": r[3], "reason": r[4],
                 "effects": json.loads(r[5])}
                for r in self.conn.execute("SELECT seq, kind, at, actor, reason, effects "
                                           "FROM incident_events ORDER BY seq")]

    def open_incident(self, reason: str, actor: str) -> dict[str, Any]:
        """Shut the service down for an incident, in one transaction: every session is revoked,
        every unused sign-in code is voided and every autoplay is stopped. While the incident is
        open, sign-in and every command are refused (the service checks ``incident()``), and the
        state survives a restart. Only ``clear_incident`` reopens the service."""
        reason, actor = reason.strip(), actor.strip()
        if not reason or not actor:
            raise ValueError("an incident needs a reason and an actor")
        now = _iso(self.clock())
        with self._tx() as c:
            last = c.execute("SELECT kind FROM incident_events ORDER BY seq DESC LIMIT 1").fetchone()
            if last is not None and last[0] == "OPEN":
                raise ValueError("an incident is already open")
            effects = {
                "sessions_revoked": c.execute("UPDATE sessions SET revoked=1 WHERE revoked=0").rowcount,
                "codes_voided": c.execute("UPDATE login_codes SET used=1 WHERE used=0").rowcount,
                "autoplay_stopped": c.execute(
                    "UPDATE autoplay SET enabled=0, next_at=NULL, stopped_reason='incident shutdown' "
                    "WHERE enabled=1").rowcount,
            }
            c.execute("INSERT INTO incident_events (kind, at, actor, reason, effects) VALUES ('OPEN',?,?,?,?)",
                      (now, actor, reason, json.dumps(effects, sort_keys=True)))
        return {"status": "INCIDENT_OPEN", "opened_at": now, "actor": actor, "reason": reason, **effects}

    def clear_incident(self, reason: str, actor: str) -> dict[str, Any]:
        """Reopen after an incident. Revoked sessions stay revoked: everyone signs in again."""
        reason, actor = reason.strip(), actor.strip()
        if not reason or not actor:
            raise ValueError("clearing an incident needs a reason and an actor")
        now = _iso(self.clock())
        with self._tx() as c:
            last = c.execute("SELECT kind FROM incident_events ORDER BY seq DESC LIMIT 1").fetchone()
            if last is None or last[0] != "OPEN":
                raise ValueError("no incident is open")
            c.execute("INSERT INTO incident_events (kind, at, actor, reason, effects) VALUES ('CLEAR',?,?,?,?)",
                      (now, actor, reason, json.dumps({}, sort_keys=True)))
        return {"status": "INCIDENT_CLEARED", "cleared_at": now, "actor": actor, "reason": reason}

    # -- receipts (append-only, content-addressed) ---------------------------------------------
    def record_receipt(self, user_id: str, kind: str, body: dict[str, Any]) -> str:
        """Append a receipt. The same owner, kind and body always yield the same id (a retry
        records nothing new), and a stored receipt can never be changed or removed."""
        canon = json.dumps(body, sort_keys=True, separators=(",", ":"), default=str)
        digest = hashlib.sha256(canon.encode()).hexdigest()
        rid = "rcpt-" + hashlib.sha256(f"{user_id}|{kind}|{canon}".encode()).hexdigest()[:20]
        self.conn.execute("INSERT OR IGNORE INTO receipts VALUES (?,?,?,?,?,?)",
                          (rid, user_id, kind, canon, digest, _iso(self.clock())))
        return rid

    def get_receipt(self, user_id: str, receipt_id: str) -> dict[str, Any]:
        row = self.conn.execute("SELECT kind, body, body_sha256, created_at FROM receipts "
                                "WHERE receipt_id=? AND user_id=?", (receipt_id, user_id)).fetchone()
        if row is None:  # another user's receipt is indistinguishable from a missing one
            raise AuthError("NOT_FOUND", "no such receipt", 404)
        kind, canon, digest, created = row
        ok = hashlib.sha256(canon.encode()).hexdigest() == digest
        return {"receipt_id": receipt_id, "kind": kind, "body": json.loads(canon),
                "body_sha256": digest, "created_at": created,
                "integrity": "VERIFIED" if ok else "MISMATCH"}

    # -- Practice-run drafts (run nothing until confirmed) --------------------------------------
    def save_run(self, user_id: str, rule_id: str, rule_version: int, start_session: int,
                 sessions: int, schedule: list[dict[str, Any]]) -> str:
        """Idempotent: the same rule version, start and length always yield the same run id."""
        key = f"{user_id}|{rule_id}|{rule_version}|{start_session}|{sessions}"
        run_id = "run-" + hashlib.sha256(key.encode()).hexdigest()[:12]
        now = _iso(self.clock())
        self.conn.execute("INSERT OR IGNORE INTO practice_runs VALUES (?,?,?,?,?,?,?,?,?,?,NULL)",
                          (run_id, user_id, rule_id, rule_version, start_session, sessions,
                           json.dumps(schedule, sort_keys=True), "DRAFT", now, now))
        return run_id

    def get_run(self, user_id: str, run_id: str) -> dict[str, Any]:
        row = self.conn.execute(
            "SELECT rule_id, rule_version, start_session, sessions, schedule, status, created_at, "
            "updated_at, result FROM practice_runs WHERE run_id=? AND user_id=?",
            (run_id, user_id)).fetchone()
        if row is None:
            raise AuthError("NOT_FOUND", "no such Practice run", 404)
        return {"run_id": run_id, "rule_id": row[0], "rule_version": int(row[1]),
                "start_session": int(row[2]), "sessions": int(row[3]), "schedule": json.loads(row[4]),
                "status": row[5], "created_at": row[6], "updated_at": row[7],
                "result": json.loads(row[8]) if row[8] else None}

    def set_run(self, run_id: str, status: str, result: dict[str, Any] | None = None) -> None:
        self.conn.execute("UPDATE practice_runs SET status=?, updated_at=?, result=? WHERE run_id=?",
                          (status, _iso(self.clock()),
                           json.dumps(result, sort_keys=True, default=str) if result else None, run_id))
