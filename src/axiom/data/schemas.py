"""Provenance-carrying data contracts.

Every material observation stored by AXIOM is a row of a *long* table whose columns are
fixed by ``OBSERVATION_COLUMNS``. Research code usually works on *wide* panels derived from
those rows, but the long table (with provenance) is what is persisted.

Time conventions
----------------
* ``session_date``: exchange-local trading-session date (naive date) the value refers to.
* ``event_time_utc``: UTC instant the value was determined (e.g. nominal exchange close).
* ``available_at_utc``: earliest UTC instant at which a decision process could have known the
  value. When the provider does not publish it, this is an *assumption* and the
  ``ASSUMED_AVAILABILITY`` quality flag is set.
* ``ingested_at_utc``: when AXIOM retrieved the raw bytes.
"""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field, field_validator


class QualityFlag(StrEnum):
    OK = "OK"
    MISSING_SENTINEL = "MISSING_SENTINEL"  # provider sentinel (e.g. -99.99) replaced by NaN
    ASSUMED_AVAILABILITY = "ASSUMED_AVAILABILITY"  # availability time not published, assumed
    NOMINAL_EVENT_TIME = "NOMINAL_EVENT_TIME"  # event time approximated (e.g. 16:00 ET close)
    ROUNDED_SOURCE = "ROUNDED_SOURCE"  # provider publishes rounded values
    FORWARD_FILLED = "FORWARD_FILLED"  # value carried forward from an earlier observation
    EXTREME_VALUE = "EXTREME_VALUE"  # passed checks but beyond a plausibility threshold
    SYNTHETIC = "SYNTHETIC"  # deterministic synthetic fixture — never real market data


class AdjustmentConvention(StrEnum):
    TOTAL_RETURN = "total_return_incl_distributions"  # simple return incl. reinvested dividends
    PRICE_RETURN = "price_return_excl_distributions"
    FX_LEVEL = "fx_level_quote_per_base"
    RATE_PERCENT_ANNUAL = "rate_percent_per_annum"
    RATE_SIMPLE_DAILY = "simple_daily_rate"
    NONE = "none"


OBSERVATION_COLUMNS: tuple[str, ...] = (
    "instrument_id",
    "session_date",
    "value",
    "field",
    "unit",
    "currency",
    "exchange",
    "event_time_utc",
    "available_at_utc",
    "ingested_at_utc",
    "source",
    "dataset",
    "dataset_version",
    "snapshot_id",
    "adjustment",
    "quality_flags",
)


class Instrument(BaseModel):
    """Stable instrument identity. ``instrument_id`` never encodes a ticker alone."""

    model_config = ConfigDict(frozen=True)

    instrument_id: str = Field(pattern=r"^[a-z0-9_.:\-]+$")
    name: str
    asset_class: str  # e.g. "equity_portfolio", "fx", "cash_rate"
    currency: str = Field(pattern=r"^[A-Z]{3}$")
    exchange: str
    tradable: bool  # False for research proxies (e.g. academic portfolios)
    proxy_note: str | None = None


class RawSnapshotManifest(BaseModel):
    """Manifest written next to every immutable raw download."""

    model_config = ConfigDict(frozen=True)

    snapshot_id: str  # sha256 hex digest of the raw bytes
    source: str
    dataset: str
    url: str
    retrieved_at_utc: datetime
    size_bytes: int
    http_status: int
    content_type: str | None = None
    last_modified: str | None = None
    etag: str | None = None
    filename: str
    notes: str | None = None

    @field_validator("snapshot_id")
    @classmethod
    def _hex(cls, v: str) -> str:
        if len(v) != 64 or any(c not in "0123456789abcdef" for c in v):
            raise ValueError("snapshot_id must be a lowercase sha256 hex digest")
        return v
