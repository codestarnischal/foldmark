"""LIVE_SHADOW: run the decision and risk path on live inputs, record the orders it would have
sent, and send nothing.

This module imports no broker adapter, order book or dispatcher, and the runner holds no object
through which an order could leave the process. A test checks the imports, and another runs a
shadow tenant through the dispatcher to show the broker sees no call.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from axiom.routing._db import append_only, connect, tx
from axiom.routing.contracts import OrderSheet, TenantMode
from axiom.routing.risk import RiskDecision, RiskFacts, RiskService
from axiom.security.signing import canonical_json

_DDL = """
CREATE TABLE IF NOT EXISTS shadow_orders (
  seq INTEGER PRIMARY KEY AUTOINCREMENT,
  sheet_digest TEXT NOT NULL,
  tenant TEXT NOT NULL,
  sheet TEXT NOT NULL,
  decision_id TEXT NOT NULL,
  would_send INTEGER NOT NULL,
  vetoes TEXT NOT NULL,
  reference_price TEXT NOT NULL,
  price_origin TEXT,
  evaluated_at TEXT NOT NULL
);
"""


@dataclass(frozen=True)
class ShadowRecord:
    sheet_digest: str
    decision: RiskDecision
    would_send: bool


class ShadowRunner:
    def __init__(self, path: Path, risk: RiskService) -> None:
        self.conn = connect(path)
        self.conn.executescript(_DDL)
        append_only(self.conn, "shadow_orders")
        self.risk = risk

    def evaluate(self, sheet: OrderSheet, facts: RiskFacts, now: datetime) -> ShadowRecord:
        if sheet.mode is not TenantMode.LIVE_SHADOW:
            raise ValueError("the shadow runner only takes LIVE_SHADOW sheets")
        decision = self.risk.check(sheet, facts, stage="shadow", now=now)
        with tx(self.conn):
            self.conn.execute(
                "INSERT INTO shadow_orders (sheet_digest, tenant, sheet, decision_id, would_send,"
                " vetoes, reference_price, price_origin, evaluated_at) VALUES (?,?,?,?,?,?,?,?,?)",
                (
                    sheet.digest,
                    sheet.tenant,
                    canonical_json(sheet.body()).decode(),
                    decision.decision_id,
                    int(decision.allowed),
                    json.dumps(decision.codes),
                    str(sheet.reference_price),
                    facts.market.price_origin,
                    now.isoformat(),
                ),
            )
        return ShadowRecord(sheet.digest, decision, decision.allowed)

    def records(self, tenant: str) -> list[dict[str, object]]:
        cur = self.conn.execute(
            "SELECT sheet_digest, decision_id, would_send, vetoes, evaluated_at FROM shadow_orders"
            " WHERE tenant=? ORDER BY seq",
            (tenant,),
        )
        return [
            {
                "sheet_digest": r[0],
                "decision_id": r[1],
                "would_send": bool(r[2]),
                "vetoes": json.loads(r[3]),
                "evaluated_at": r[4],
                "label": "SHADOW (not sent)",
            }
            for r in cur
        ]
