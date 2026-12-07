"""Calendar jobs that run once per session and survive a crash or restart without double effects.

A job is identified by a key such as ``forecast:41`` or ``rules:<user>:41``. ``run_once`` claims the
key with a lease, runs the body, then marks it DONE with the body's result. Outcomes:

* the key is DONE: the stored result is returned and the body does not run again;
* another runner holds an unexpired lease: nothing runs (LEASED);
* a previous runner crashed (lease expired while RUNNING) or failed: the body runs again, up to
  ``max_attempts`` in total, after which the job stays FAILED until an operator looks at it.

Exactly-once *effects* therefore rest on two things together: this claim, and job bodies that are
idempotent on their own (deterministic record ids, or a check for the effect before acting). A
crash between the effect and ``finish`` re-runs the body, which must find the effect and not repeat
it. Tests exercise that path.
"""

from __future__ import annotations

import json
import sqlite3
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

DDL = """
CREATE TABLE IF NOT EXISTS jobs (
    job_key TEXT PRIMARY KEY, kind TEXT NOT NULL, session INTEGER, status TEXT NOT NULL,
    attempts INTEGER NOT NULL, owner TEXT, lease_until REAL, started_at TEXT, finished_at TEXT,
    result TEXT, error TEXT);
CREATE INDEX IF NOT EXISTS jobs_by_status ON jobs (status);
"""


def _iso(ts: float) -> str:
    return datetime.fromtimestamp(ts, UTC).isoformat()


@dataclass(frozen=True)
class JobOutcome:
    job_key: str
    status: str  # DONE | ALREADY_DONE | LEASED | GAVE_UP
    attempt: int
    result: dict[str, Any] | None


class JobError(RuntimeError):
    pass


class JobStore:
    def __init__(self, path: Path, clock: Callable[[], float] = time.time) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(path, isolation_level=None, check_same_thread=False, timeout=10)
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.executescript(DDL)
        self.clock = clock

    def close(self) -> None:
        self.conn.close()

    def claim(
        self,
        key: str,
        kind: str,
        session: int | None,
        owner: str,
        *,
        lease_s: float,
        max_attempts: int,
    ) -> tuple[str, int, dict[str, Any] | None]:
        """Returns (CLAIMED|ALREADY_DONE|LEASED|GAVE_UP, attempt, stored result)."""
        now = self.clock()
        c = self.conn
        c.execute("BEGIN IMMEDIATE")
        try:
            r = c.execute(
                "SELECT status, attempts, lease_until, result FROM jobs WHERE job_key=?", (key,)
            ).fetchone()
            if r is None:
                c.execute(
                    "INSERT INTO jobs VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                    (
                        key,
                        kind,
                        session,
                        "RUNNING",
                        1,
                        owner,
                        now + lease_s,
                        _iso(now),
                        None,
                        None,
                        None,
                    ),
                )
                out: tuple[str, int, dict[str, Any] | None] = ("CLAIMED", 1, None)
            else:
                status, attempts, lease_until, result = r
                if status == "DONE":
                    out = ("ALREADY_DONE", attempts, json.loads(result))
                elif status == "RUNNING" and lease_until is not None and lease_until > now:
                    out = ("LEASED", attempts, None)
                elif attempts >= max_attempts:
                    out = ("GAVE_UP", attempts, None)
                else:  # crashed (expired lease) or failed: try again
                    c.execute(
                        "UPDATE jobs SET status='RUNNING', attempts=?, owner=?, lease_until=?, "
                        "started_at=? WHERE job_key=?",
                        (attempts + 1, owner, now + lease_s, _iso(now), key),
                    )
                    out = ("CLAIMED", attempts + 1, None)
            c.execute("COMMIT")
            return out
        except BaseException:
            c.execute("ROLLBACK")
            raise

    def _close_out(
        self, key: str, owner: str, status: str, result: str | None, error: str | None
    ) -> None:
        cur = self.conn.execute(
            "UPDATE jobs SET status=?, finished_at=?, result=?, error=?, lease_until=NULL "
            "WHERE job_key=? AND owner=? AND status='RUNNING'",
            (status, _iso(self.clock()), result, error, key, owner),
        )
        if cur.rowcount != 1:
            raise JobError(f"job {key}: lease lost before it finished")

    def finish(self, key: str, owner: str, result: dict[str, Any]) -> None:
        self._close_out(key, owner, "DONE", json.dumps(result, sort_keys=True), None)

    def fail(self, key: str, owner: str, error: str) -> None:
        self._close_out(key, owner, "FAILED", None, error[:500])

    def get(self, key: str) -> dict[str, Any] | None:
        cur = self.conn.execute("SELECT * FROM jobs WHERE job_key=?", (key,))
        r = cur.fetchone()
        if r is None:
            return None
        row = dict(zip([d[0] for d in cur.description], r, strict=True))
        row["result"] = json.loads(row["result"]) if row["result"] else None
        return row

    def done_keys(self, prefix: str) -> set[str]:
        rows = self.conn.execute(
            "SELECT job_key FROM jobs WHERE status='DONE' AND job_key LIKE ?", (prefix + "%",)
        )
        return {r[0] for r in rows}

    def summary(self) -> dict[str, Any]:
        counts = dict(
            self.conn.execute("SELECT status, COUNT(*) FROM jobs GROUP BY status").fetchall()
        )
        last = self.conn.execute(
            "SELECT MAX(finished_at) FROM jobs WHERE status='DONE'"
        ).fetchone()[0]
        failed = [
            {"job_key": k, "kind": kd, "attempts": a, "error": e}
            for k, kd, a, e in self.conn.execute(
                "SELECT job_key, kind, attempts, error FROM jobs WHERE status='FAILED' ORDER BY job_key"
            )
        ]
        return {"counts": counts, "last_finished_at": last, "failed": failed}


def run_once(
    store: JobStore,
    key: str,
    kind: str,
    session: int | None,
    body: Callable[[], dict[str, Any]],
    *,
    owner: str,
    lease_s: float = 120.0,
    max_attempts: int = 3,
) -> JobOutcome:
    """Run ``body`` for ``key`` unless it is already done or held. Exceptions from the body are
    recorded on the job (FAILED) and re-raised to the caller."""
    status, attempt, stored = store.claim(
        key, kind, session, owner, lease_s=lease_s, max_attempts=max_attempts
    )
    if status != "CLAIMED":
        return JobOutcome(key, status, attempt, stored)
    try:
        result = body()
    except BaseException as e:
        store.fail(key, owner, f"{type(e).__name__}: {e}")
        raise
    store.finish(key, owner, result)
    return JobOutcome(key, "DONE", attempt, result)
