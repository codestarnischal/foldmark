"""Transactional, append-only, hash-chained event ledger (SQLite).

* Every state change is an event appended inside one SQLite transaction together with the
  account's snapshot (state hash + version), so a crash can never leave them disagreeing.
* Commands carry idempotency keys unique per (tenant, mode): a retried command returns the
  original events and has no further effect. Reusing a key for another account or a different
  request is refused (``IdempotencyConflict``).
* Writes are optimistic: inside the write transaction the stored snapshot version must equal the
  version the caller's state was computed from, so two writers cannot both spend the same cash
  (``ConcurrencyError``), and an account id cannot be opened twice in any mode.
* ``replay`` recomputes state from events and checks the hash chain and the stored snapshot;
  any disagreement raises ``ReconciliationError`` (fail closed).

The hash chain (over every column, including the idempotency key and command sequence) detects
accidental corruption or naive edits of stored rows. Someone with write access can still truncate
the tail and recompute snapshots: the chain is not a signature and does not by itself prove
completeness or append-only storage (BUILD_SPEC §7). External anchoring of checkpoints is needed.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Any

from axiom.execution.state import AccountState, InvariantError, Mode, apply, replay

SCHEMA_VERSION = 2  # v2: hash covers idempotency_key and command_seq
GENESIS = "0" * 64

DDL = """
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS events (
    seq INTEGER PRIMARY KEY AUTOINCREMENT,
    event_id TEXT NOT NULL UNIQUE,
    tenant TEXT NOT NULL,
    account TEXT NOT NULL,
    mode TEXT NOT NULL,
    kind TEXT NOT NULL,
    occurred_at TEXT NOT NULL,
    idempotency_key TEXT,
    command_seq INTEGER NOT NULL,
    payload TEXT NOT NULL,
    prev_hash TEXT NOT NULL,
    hash TEXT NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS idem ON events (tenant, mode, idempotency_key)
    WHERE idempotency_key IS NOT NULL;
CREATE INDEX IF NOT EXISTS by_account ON events (tenant, account, seq);
CREATE TABLE IF NOT EXISTS snapshots (
    tenant TEXT NOT NULL,
    account TEXT NOT NULL,
    mode TEXT NOT NULL,
    version INTEGER NOT NULL,
    state_hash TEXT NOT NULL,
    last_seq INTEGER NOT NULL,
    PRIMARY KEY (tenant, account)
);
"""


class ReconciliationError(RuntimeError):
    pass


class LedgerError(RuntimeError):
    pass


class ConcurrencyError(LedgerError):
    """The account changed since the caller read it (another writer, or a stale cached state)."""


class IdempotencyConflict(LedgerError):
    """An idempotency key was reused for a different account or a different request."""


def _canon(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), default=str)


def _event_hash(prev: str, row: dict[str, Any]) -> str:
    body = {
        k: row[k]
        for k in (
            "event_id",
            "tenant",
            "account",
            "mode",
            "kind",
            "occurred_at",
            "idempotency_key",
            "command_seq",
            "payload",
        )
    }
    return hashlib.sha256((prev + _canon(body)).encode()).hexdigest()


class Ledger:
    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        # Explicit transactions. The API serialises access with a lock, so the connection may be
        # used from its worker threads.
        self.conn = sqlite3.connect(self.path, isolation_level=None, check_same_thread=False)
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.execute("PRAGMA foreign_keys=ON")
        self.conn.executescript(DDL)
        cur = self.conn.execute("SELECT value FROM meta WHERE key='schema_version'")
        row = cur.fetchone()
        if row is None:
            self.conn.execute(
                "INSERT INTO meta VALUES ('schema_version', ?)", (str(SCHEMA_VERSION),)
            )
        elif int(row[0]) != SCHEMA_VERSION:
            raise LedgerError(
                f"ledger schema {row[0]} != code schema {SCHEMA_VERSION}; migrate first"
            )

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

    # -- reads ---------------------------------------------------------------------------------
    def events(self, tenant: str, account: str) -> list[dict[str, Any]]:
        cur = self.conn.execute(
            "SELECT seq, event_id, tenant, account, mode, kind, occurred_at, idempotency_key, "
            "command_seq, payload, prev_hash, hash FROM events WHERE tenant=? AND account=? ORDER BY seq",
            (tenant, account),
        )
        cols = [c[0] for c in cur.description]
        out = []
        for r in cur.fetchall():
            d = dict(zip(cols, r, strict=True))
            d["payload"] = json.loads(d["payload"])
            out.append(d)
        return out

    def accounts(self) -> list[tuple[str, str, str]]:
        cur = self.conn.execute(
            "SELECT tenant, account, mode FROM snapshots ORDER BY tenant, account"
        )
        return [tuple(r) for r in cur.fetchall()]

    def _last_hash(self) -> str:
        r = self.conn.execute("SELECT hash FROM events ORDER BY seq DESC LIMIT 1").fetchone()
        return r[0] if r else GENESIS

    def load(self, tenant: str, account: str) -> AccountState:
        """Replay and reconcile against the stored snapshot (used at start-up and on demand)."""
        self.verify_chain()
        evs = self.events(tenant, account)
        if not evs:
            raise LedgerError(f"no such account {tenant}/{account}")
        try:
            st = replay(account, tenant, evs[0]["mode"], evs)
        except InvariantError as e:
            raise ReconciliationError(
                f"{tenant}/{account}: stored events break an invariant: {e}"
            ) from e
        snap = self.conn.execute(
            "SELECT version, state_hash, last_seq FROM snapshots WHERE tenant=? AND account=?",
            (tenant, account),
        ).fetchone()
        if (
            snap is None
            or snap[0] != st.version
            or snap[1] != st.state_hash()
            or snap[2] != evs[-1]["seq"]
        ):
            raise ReconciliationError(
                f"{tenant}/{account}: replayed state (v{st.version}, {st.state_hash()[:12]}) "
                f"disagrees with snapshot {snap}"
            )
        return st

    def verify_chain(self) -> None:
        prev = GENESIS
        cur = self.conn.execute(
            "SELECT event_id, tenant, account, mode, kind, occurred_at, idempotency_key, command_seq, "
            "payload, prev_hash, hash FROM events ORDER BY seq"
        )
        for r in cur.fetchall():
            row = dict(
                zip(
                    (
                        "event_id",
                        "tenant",
                        "account",
                        "mode",
                        "kind",
                        "occurred_at",
                        "idempotency_key",
                        "command_seq",
                        "payload",
                        "prev_hash",
                        "hash",
                    ),
                    r,
                    strict=True,
                )
            )
            row["payload"] = json.loads(row["payload"])
            if row["prev_hash"] != prev or _event_hash(prev, row) != row["hash"]:
                raise ReconciliationError(f"hash chain broken at event {row['event_id']}")
            prev = row["hash"]

    def find_command(self, tenant: str, mode: str, key: str) -> list[dict[str, Any]] | None:
        r = self.conn.execute(
            "SELECT command_seq FROM events WHERE tenant=? AND mode=? AND idempotency_key=?",
            (tenant, mode, key),
        ).fetchone()
        if r is None:
            return None
        cur = self.conn.execute(
            "SELECT event_id, account, kind, payload FROM events WHERE command_seq=? ORDER BY seq",
            (r[0],),
        )
        return [
            {"event_id": e, "account": a, "kind": k, "payload": json.loads(p)}
            for e, a, k, p in cur.fetchall()
        ]

    def check_replay(
        self,
        state: AccountState,
        prior: list[dict[str, Any]],
        drafts: list[tuple[str, dict[str, Any]]] | None,
    ) -> None:
        """A replayed key must belong to this account (and, if given, to the same request)."""
        if any(e["account"] != state.account_id for e in prior):
            raise IdempotencyConflict("idempotency key already used by another account")
        if drafts is not None:
            want = [(k, json.loads(_canon(p))) for k, p in drafts]
            got = [(e["kind"], e["payload"]) for e in prior]
            if want != got:
                raise IdempotencyConflict("idempotency key already used for a different request")

    # -- writes --------------------------------------------------------------------------------
    def append(
        self,
        state: AccountState,
        drafts: list[tuple[str, dict[str, Any]]],
        *,
        occurred_at: datetime,
        idempotency_key: str | None = None,
    ) -> tuple[AccountState, list[dict[str, Any]], bool]:
        """Atomically apply and persist a command's events.

        Returns (new state, events, replayed). If the idempotency key was already used, nothing is
        written and the original events are returned with ``replayed=True``.
        """
        mode = Mode(state.mode).value  # refuses anything that is not DEMO/PRACTICE
        if idempotency_key:
            prior = self.find_command(state.tenant, mode, idempotency_key)
            if prior is not None:
                self.check_replay(state, prior, drafts)
                # Return the stored state, never the caller's (possibly stale) copy.
                return self.load(state.tenant, state.account_id), prior, True
        with self._tx() as c:
            snap = c.execute(
                "SELECT version FROM snapshots WHERE tenant=? AND account=?",
                (state.tenant, state.account_id),
            ).fetchone()
            if (snap[0] if snap else 0) != state.version:
                raise ConcurrencyError(
                    f"{state.tenant}/{state.account_id}: stored version "
                    f"{snap[0] if snap else 0} != caller's version {state.version}"
                )
            prev = self._last_hash()
            r = c.execute("SELECT COALESCE(MAX(seq), 0) FROM events").fetchone()
            command_seq = int(r[0]) + 1
            st = state
            written = []
            for i, (kind, payload) in enumerate(drafts):
                row = {
                    "event_id": str(uuid.uuid4()),
                    "tenant": state.tenant,
                    "account": state.account_id,
                    "mode": mode,
                    "kind": kind,
                    "occurred_at": occurred_at.isoformat(),
                    "idempotency_key": idempotency_key if i == 0 else None,
                    "command_seq": command_seq,
                    "payload": json.loads(_canon(payload)),
                }
                st = apply(st, row)  # raises InvariantError -> ROLLBACK, nothing persisted
                h = _event_hash(prev, row)
                c.execute(
                    "INSERT INTO events (event_id, tenant, account, mode, kind, occurred_at, "
                    "idempotency_key, command_seq, payload, prev_hash, hash) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                    (
                        row["event_id"],
                        row["tenant"],
                        row["account"],
                        mode,
                        kind,
                        row["occurred_at"],
                        row["idempotency_key"],
                        command_seq,
                        _canon(row["payload"]),
                        prev,
                        h,
                    ),
                )
                prev = h
                written.append(row)
            last_seq = c.execute("SELECT MAX(seq) FROM events").fetchone()[0]
            c.execute(
                "INSERT INTO snapshots (tenant, account, mode, version, state_hash, last_seq) "
                "VALUES (?,?,?,?,?,?) ON CONFLICT (tenant, account) DO UPDATE SET "
                "version=excluded.version, state_hash=excluded.state_hash, last_seq=excluded.last_seq",
                (st.tenant, st.account_id, mode, st.version, st.state_hash(), last_seq),
            )
        return st, written, False
