"""Deployment control, signed operator authorization, per-tenant modes, and the pause/kill gate.

Live dispatch is off unless *every* layer agrees, and the layers are owned by different parties:

* the deployment capability (an environment setting only an operator can change, absent = off);
* an ML-DSA-65 operator authorization naming tenant, account, broker, environment, a per-order
  cap and an expiry, verified against an operator key pinned in deployment configuration;
* the tenant's mode (LIVE_APPROVE), changed only through a risk-checked transition;
* a trade-scoped broker connection (scope comes from the adapter, never from configuration);
* a per-order user approval with step-up, bound to the exact order sheet digest.
"""

from __future__ import annotations

import base64
import threading
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

from axiom.routing._db import append_only, connect, tx
from axiom.routing.contracts import TenantMode
from axiom.security.signing import (
    Signer,
    canonical_json,
    key_id_for,
    verify_signature,
)

LIVE_CAPABILITY_ENV = "FOLDMARK_LIVE_ORDER_CAPABILITY"
LIVE_CAPABILITY_VALUE = "enabled"  # the only value that turns it on; anything else is off
ENVIRONMENT_ENV = "FOLDMARK_ENVIRONMENT"


@dataclass(frozen=True)
class DeploymentControls:
    environment: str = "local"
    live_order_capability: bool = False

    @classmethod
    def from_env(cls, env: Mapping[str, str]) -> DeploymentControls:
        return cls(
            environment=env.get(ENVIRONMENT_ENV, "local"),
            live_order_capability=env.get(LIVE_CAPABILITY_ENV) == LIVE_CAPABILITY_VALUE,
        )


# -- operator authorization -------------------------------------------------------------------

AUTH_DOMAIN = b"foldmark/operator-authorization/v1\n"


@dataclass(frozen=True)
class OperatorAuthorization:
    authorization_id: str
    operator: str
    tenant: str
    account: str
    broker: str
    environment: str
    max_order_notional_base: str  # decimal string, base currency
    issued_at: str  # ISO-8601 UTC
    expires_at: str
    key_id: str
    signature: str = ""  # base64 ML-DSA-65 over AUTH_DOMAIN + canonical body

    def body(self) -> dict[str, Any]:
        d = dict(self.__dict__)
        d.pop("signature")
        return d

    def message(self) -> bytes:
        return AUTH_DOMAIN + canonical_json(self.body())

    def to_json(self) -> str:
        return canonical_json(dict(self.__dict__)).decode()

    @classmethod
    def from_json(cls, text: str) -> OperatorAuthorization:
        import json

        return cls(**json.loads(text))


def issue_authorization(signer: Signer, **fields: str) -> OperatorAuthorization:
    unsigned = OperatorAuthorization(key_id=signer.key_id, **fields)
    sig = base64.b64encode(signer.sign(unsigned.message())).decode()
    return OperatorAuthorization(**{**unsigned.__dict__, "signature": sig})


def verify_authorization(
    auth: OperatorAuthorization | None,
    pinned_operator_keys: tuple[str, ...],
    *,
    now: datetime,
    tenant: str,
    account: str,
    broker: str,
    environment: str,
    order_value_base: Decimal | None = None,
) -> list[str]:
    """Empty when the authorization is valid for this exact use; otherwise every reason it is not."""
    if auth is None:
        return ["no operator authorization"]
    pins = {key_id_for(pem): pem for pem in pinned_operator_keys}
    pem = pins.get(auth.key_id)
    if pem is None:
        return [f"authorization key {auth.key_id} is not a pinned operator key"]
    try:
        sig = base64.b64decode(auth.signature, validate=True)
    except ValueError:
        return ["authorization signature is not base64"]
    if not verify_signature(pem, auth.message(), sig):
        return ["authorization signature does not verify"]
    gaps = []
    issued = datetime.fromisoformat(auth.issued_at)
    expires = datetime.fromisoformat(auth.expires_at)
    if now < issued:
        gaps.append("authorization not yet valid")
    if now >= expires:
        gaps.append("authorization expired")
    for name, want, got in (
        ("tenant", tenant, auth.tenant),
        ("account", account, auth.account),
        ("broker", broker, auth.broker),
        ("environment", environment, auth.environment),
    ):
        if want != got:
            gaps.append(f"authorization is for {name} {got}, not {want}")
    if order_value_base is not None and order_value_base > Decimal(auth.max_order_notional_base):
        gaps.append(
            f"order value {order_value_base} exceeds the authorized {auth.max_order_notional_base}"
        )
    return gaps


# -- per-tenant modes -------------------------------------------------------------------------

_MODE_DDL = """
CREATE TABLE IF NOT EXISTS mode_events (
  seq INTEGER PRIMARY KEY AUTOINCREMENT,
  tenant TEXT NOT NULL,
  mode TEXT NOT NULL,
  actor TEXT NOT NULL,
  at TEXT NOT NULL,
  decision_id TEXT NOT NULL
);
"""


class TenantModeBook:
    """Append-only record of each tenant's mode. A tenant with no record is in PRACTICE."""

    def __init__(self, path: Path) -> None:
        self.conn = connect(path)
        self.conn.executescript(_MODE_DDL)
        append_only(self.conn, "mode_events")

    def mode(self, tenant: str) -> TenantMode:
        row = self.conn.execute(
            "SELECT mode FROM mode_events WHERE tenant=? ORDER BY seq DESC LIMIT 1", (tenant,)
        ).fetchone()
        return TenantMode(row[0]) if row else TenantMode.PRACTICE

    def record(
        self, tenant: str, mode: TenantMode, actor: str, at: datetime, decision_id: str
    ) -> None:
        with tx(self.conn):
            self.conn.execute(
                "INSERT INTO mode_events (tenant, mode, actor, at, decision_id) VALUES (?,?,?,?,?)",
                (tenant, mode.value, actor, at.isoformat(), decision_id),
            )

    def history(self, tenant: str) -> list[tuple[str, str, str]]:
        return [
            (r[0], r[1], r[2])
            for r in self.conn.execute(
                "SELECT mode, actor, at FROM mode_events WHERE tenant=? ORDER BY seq", (tenant,)
            )
        ]


# -- pause / kill switch and the submit boundary ------------------------------------------------

_CONTROL_DDL = """
CREATE TABLE IF NOT EXISTS control_events (
  seq INTEGER PRIMARY KEY AUTOINCREMENT,
  scope TEXT NOT NULL,          -- a tenant id, or '*' for the global kill switch
  kind TEXT NOT NULL,           -- PAUSE | RESUME | KILL | UNKILL
  actor TEXT NOT NULL,
  at TEXT NOT NULL,
  reason TEXT NOT NULL
);
"""


class SubmissionBlocked(RuntimeError):
    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


@dataclass(frozen=True)
class ControlState:
    paused: bool
    kill_switch: bool


class SubmitGate:
    """The last boundary before an order leaves the process.

    ``submission(tenant)`` is held for the duration of the broker submit call, and ``pause`` and
    ``kill`` take the same lock. So when ``pause`` returns, every submission that started earlier
    has finished (and is listed as an open order), and no later submission can start. In a
    multi-process deployment the same rule needs a shared lock (a PostgreSQL advisory lock per
    tenant); this single-process implementation uses a threading lock plus the SQLite record.
    """

    def __init__(self, path: Path) -> None:
        self.conn = connect(path)
        self.conn.executescript(_CONTROL_DDL)
        append_only(self.conn, "control_events")
        self._lock = threading.Lock()

    def _last(self, scope: str, kinds: tuple[str, str]) -> str | None:
        row = self.conn.execute(
            "SELECT kind FROM control_events WHERE scope=? AND kind IN (?,?) ORDER BY seq DESC LIMIT 1",
            (scope, *kinds),
        ).fetchone()
        return row[0] if row else None

    def state(self, tenant: str) -> ControlState:
        return ControlState(
            paused=self._last(tenant, ("PAUSE", "RESUME")) == "PAUSE",
            kill_switch=self._last("*", ("KILL", "UNKILL")) == "KILL",
        )

    def _append(self, scope: str, kind: str, actor: str, at: datetime, reason: str) -> None:
        with self._lock, tx(self.conn):
            self.conn.execute(
                "INSERT INTO control_events (scope, kind, actor, at, reason) VALUES (?,?,?,?,?)",
                (scope, kind, actor, at.isoformat(), reason),
            )

    def pause(self, tenant: str, actor: str, at: datetime, reason: str = "user pause") -> None:
        self._append(tenant, "PAUSE", actor, at, reason)

    def resume(self, tenant: str, actor: str, at: datetime, reason: str = "user resume") -> None:
        self._append(tenant, "RESUME", actor, at, reason)

    def kill(self, actor: str, at: datetime, reason: str) -> None:
        self._append("*", "KILL", actor, at, reason)

    def unkill(self, actor: str, at: datetime, reason: str) -> None:
        self._append("*", "UNKILL", actor, at, reason)

    @contextmanager
    def submission(self, tenant: str) -> Iterator[None]:
        with self._lock:
            st = self.state(tenant)
            if st.kill_switch:
                raise SubmissionBlocked("KILL_SWITCH")
            if st.paused:
                raise SubmissionBlocked("PAUSED")
            yield
