"""Names shared by the Practice service and Ask Foldmark (``axiom.api.ask``)."""

from __future__ import annotations

ACCOUNT = "practice"
DRIFT_RULE_ID = "drift-us"
LEDGER_SOURCE = "ledger:practice"  # the simulator ledger: authoritative for Practice state
LIMITATIONS = [
    "Simulated money on a synthetic market fixture: prices, volumes and FX are invented.",
    "No forecasting model has passed its preregistered validation; nothing here is advice.",
    "Practice orders never reach a broker.",
]


class ServiceError(Exception):
    def __init__(self, code: str, message: str, status: int = 400, recovery: str = "") -> None:
        super().__init__(message)
        self.code, self.status, self.recovery = code, status, recovery
