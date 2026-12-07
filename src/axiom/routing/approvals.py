"""Per-order approvals bound to the order sheet digest, with step-up for live orders.

An approval names one digest. Any change to the order (quantity, price, instrument, expiry, the
data snapshot or account version it was computed from, the model or policy version) produces a
different digest, so the old approval authorizes nothing and the changed order needs a fresh one.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path

from axiom.routing._db import append_only, connect, tx
from axiom.routing.contracts import Approval, OrderSheet, StepUp, TenantMode

APPROVAL_TTL = timedelta(minutes=15)

_DDL = """
CREATE TABLE IF NOT EXISTS step_ups (
  step_up_id TEXT PRIMARY KEY,
  tenant TEXT NOT NULL,
  user TEXT NOT NULL,
  method TEXT NOT NULL,
  verified_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS approvals (
  seq INTEGER PRIMARY KEY AUTOINCREMENT,
  sheet_digest TEXT NOT NULL,
  tenant TEXT NOT NULL,
  account TEXT NOT NULL,
  approved_by TEXT NOT NULL,
  approved_at TEXT NOT NULL,
  expires_at TEXT NOT NULL,
  step_up_id TEXT,
  channel TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS revocations (
  seq INTEGER PRIMARY KEY AUTOINCREMENT,
  sheet_digest TEXT NOT NULL,
  revoked_by TEXT NOT NULL,
  revoked_at TEXT NOT NULL
);
"""


class ApprovalError(ValueError):
    pass


class ApprovalBook:
    def __init__(self, path: Path) -> None:
        self.conn = connect(path)
        self.conn.executescript(_DDL)
        append_only(self.conn, "step_ups", "approvals", "revocations")

    def record_step_up(self, su: StepUp) -> None:
        with tx(self.conn):
            self.conn.execute(
                "INSERT INTO step_ups VALUES (?,?,?,?,?)",
                (su.step_up_id, su.tenant, su.user, su.method, su.verified_at.isoformat()),
            )

    def step_up(self, step_up_id: str | None) -> StepUp | None:
        if step_up_id is None:
            return None
        r = self.conn.execute(
            "SELECT step_up_id, tenant, user, method, verified_at FROM step_ups WHERE step_up_id=?",
            (step_up_id,),
        ).fetchone()
        if r is None:
            return None
        return StepUp(r[0], r[1], r[2], r[3], datetime.fromisoformat(r[4]))

    def approve(
        self,
        sheet: OrderSheet,
        *,
        user: str,
        now: datetime,
        channel: str = "ui",
        step_up_id: str | None = None,
        ttl: timedelta = APPROVAL_TTL,
    ) -> Approval:
        if sheet.mode in (TenantMode.LIVE_OBSERVE, TenantMode.LIVE_SHADOW):
            raise ApprovalError(f"{sheet.mode} places no orders, so there is nothing to approve")
        if sheet.mode is TenantMode.LIVE_APPROVE and channel != "ui":
            raise ApprovalError("live orders are approved one at a time in the app")
        if sheet.expires_at <= now:
            raise ApprovalError("the proposal has expired; ask for a fresh one")
        appr = Approval(
            sheet_digest=sheet.digest,
            tenant=sheet.tenant,
            account=sheet.account,
            approved_by=user,
            approved_at=now,
            expires_at=min(sheet.expires_at, now + ttl),
            step_up_id=step_up_id,
            channel=channel,
        )
        with tx(self.conn):
            self.conn.execute(
                "INSERT INTO approvals (sheet_digest, tenant, account, approved_by, approved_at,"
                " expires_at, step_up_id, channel) VALUES (?,?,?,?,?,?,?,?)",
                (
                    appr.sheet_digest,
                    appr.tenant,
                    appr.account,
                    appr.approved_by,
                    appr.approved_at.isoformat(),
                    appr.expires_at.isoformat(),
                    appr.step_up_id,
                    appr.channel,
                ),
            )
        return appr

    def revoke(self, sheet_digest: str, *, user: str, now: datetime) -> None:
        with tx(self.conn):
            self.conn.execute(
                "INSERT INTO revocations (sheet_digest, revoked_by, revoked_at) VALUES (?,?,?)",
                (sheet_digest, user, now.isoformat()),
            )

    def current(self, sheet_digest: str, tenant: str) -> Approval | None:
        """The latest approval of this digest for this tenant, unless revoked after it."""
        r = self.conn.execute(
            "SELECT seq, sheet_digest, tenant, account, approved_by, approved_at, expires_at,"
            " step_up_id, channel FROM approvals WHERE sheet_digest=? AND tenant=?"
            " ORDER BY seq DESC LIMIT 1",
            (sheet_digest, tenant),
        ).fetchone()
        if r is None:
            return None
        revoked = self.conn.execute(
            "SELECT 1 FROM revocations WHERE sheet_digest=? AND revoked_at >= ? LIMIT 1",
            (sheet_digest, r[5]),
        ).fetchone()
        if revoked:
            return None
        return Approval(
            sheet_digest=r[1],
            tenant=r[2],
            account=r[3],
            approved_by=r[4],
            approved_at=datetime.fromisoformat(r[5]),
            expires_at=datetime.fromisoformat(r[6]),
            step_up_id=r[7],
            channel=r[8],
        )
