"""Service configuration. Defaults are for the local, disposable Practice demo only."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


class ConfigError(RuntimeError):
    pass


@dataclass(frozen=True)
class Settings:
    data_dir: Path
    environment: str = "demo"  # demo | staging | production
    mailbox: str = "local"  # local (demo inbox, never in production) | none
    code_ttl_seconds: int = 600
    code_max_attempts: int = 5
    code_max_sends_per_hour: int = 5
    session_ttl_seconds: int = 7 * 24 * 3600

    @property
    def product_db(self) -> Path:
        return self.data_dir / "product.sqlite"

    @property
    def ledger_db(self) -> Path:
        return self.data_dir / "ledger.sqlite"

    def validate(self) -> None:
        if self.environment not in ("demo", "staging", "production"):
            raise ConfigError(f"unknown environment {self.environment!r}")
        if self.mailbox not in ("local", "none"):
            raise ConfigError(f"unknown mailbox {self.mailbox!r}")
        if self.environment == "production" and self.mailbox == "local":
            raise ConfigError("the local demo mailbox cannot be enabled in production")
        if self.environment != "demo":
            # Only the fixture-backed Practice demo exists; a hosted deployment needs separate
            # operator authorisation, real email delivery, TLS and a reviewed data store.
            raise ConfigError("only environment=demo is implemented in this build")

    @staticmethod
    def from_env() -> Settings:
        s = Settings(
            data_dir=Path(os.environ.get("FOLDMARK_DATA_DIR", "var/foldmark-demo")),
            environment=os.environ.get("FOLDMARK_ENV", "demo"),
            mailbox=os.environ.get("FOLDMARK_MAILBOX", "local"),
        )
        s.validate()
        return s
