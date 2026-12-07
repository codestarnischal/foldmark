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
    worker: bool = True  # background engine thread inside ``axiom serve`` (jobs, autoplay, checks)
    worker_tick_seconds: float = 1.0
    chain_check_seconds: float = 30.0
    web_dir: Path | None = None  # built web client served at "/" (same origin as the API)
    # Public demo hosting (FOLDMARK_PUBLIC_DEMO=1): the only setting under which `axiom serve`
    # binds a non-loopback address. Still environment=demo: SYNTHETIC data, simulated money,
    # the demo mailbox, no broker. Approved by the operator for a hosted demo only.
    public_demo: bool = False

    @property
    def product_db(self) -> Path:
        return self.data_dir / "product.sqlite"

    @property
    def ledger_db(self) -> Path:
        return self.data_dir / "ledger.sqlite"

    @property
    def engine_db(self) -> Path:
        """Forecast records, scores, coverage and the job table (no account data)."""
        return self.data_dir / "engine.sqlite"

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
        if not 0.05 <= self.worker_tick_seconds <= 60:
            raise ConfigError("worker_tick_seconds must be between 0.05 and 60")

    @staticmethod
    def from_env() -> Settings:
        s = Settings(
            data_dir=Path(os.environ.get("FOLDMARK_DATA_DIR", "var/foldmark-demo")),
            environment=os.environ.get("FOLDMARK_ENV", "demo"),
            mailbox=os.environ.get("FOLDMARK_MAILBOX", "local"),
            worker=os.environ.get("FOLDMARK_WORKER", "1") != "0",
            web_dir=_web_dir(),
            public_demo=os.environ.get("FOLDMARK_PUBLIC_DEMO", "0") == "1",
        )
        s.validate()
        return s


def _web_dir() -> Path | None:
    """FOLDMARK_WEB_DIR, else the default web build location if it has been built; "" disables."""
    from axiom.paths import repo_root

    env = os.environ.get("FOLDMARK_WEB_DIR")
    if env is not None:
        return Path(env) if env else None
    default = repo_root() / "apps" / "mobile" / "dist"
    return default if (default / "index.html").is_file() else None
