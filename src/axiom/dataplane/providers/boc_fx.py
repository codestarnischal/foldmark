"""Bank of Canada Valet: daily average USD/CAD (series FXUSDCAD) as canonical FX events.

Licence and use (docs/REFERENCES_VERIFIED.md, checked 2026-12-07): open data without a key; stay
within the Bank's request limits and store responses rather than re-requesting; rates are
**indicative** daily averages for statistical and analytical use, not executable prices; attribute
the Bank of Canada when displaying them. The exact attribution wording on the terms page was not
read in this run, so displays use "Source: Bank of Canada (indicative daily average)".

Timing: the Bank publishes daily averages by 16:30 ET each business day (later in extraordinary
conditions). Each fixing is stamped observed at 16:30 America/Toronto on its date and available at
the same instant, flagged ASSUMED_AVAILABILITY (the publication instant is a stated bound, not an
observed time) and INDICATIVE. A re-fetch that changes a value appends a new version.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime, time
from decimal import Decimal, InvalidOperation
from pathlib import Path
from zoneinfo import ZoneInfo

from axiom.dataplane.events import Event, EventError, FeedMode, FxRate, Origin, Quality
from axiom.dataplane.store import EventStore

SOURCE = "bank_of_canada_valet"
SERIES = "FXUSDCAD"
PUBLISHED_BY = time(16, 30)
TORONTO = ZoneInfo("America/Toronto")
ATTRIBUTION = "Source: Bank of Canada (indicative daily average)"
VALET_URL = "https://www.bankofcanada.ca/valet/observations/{series}/json"


def fixing_instant(day: date) -> datetime:
    return datetime.combine(day, PUBLISHED_BY, tzinfo=TORONTO).astimezone(UTC)


@dataclass(frozen=True)
class ValetBatch:
    events: list[Event]
    skipped_missing: list[str]  # dates with an empty value (holidays, gaps)
    unit: str


def parse(
    text: str, ingested_at: datetime, origin: Origin, source_version: str, series: str = SERIES
) -> ValetBatch:
    if origin not in (Origin.OBSERVED, Origin.RECORDED):
        raise EventError("Bank of Canada data is real: origin must be OBSERVED or RECORDED")
    payload = json.loads(text)
    detail = payload.get("seriesDetail", {}).get(series, {})
    unit = detail.get("metadata", {}).get("unit", "")
    if series == SERIES and unit and unit != "Canadian dollars per US dollar":
        raise EventError(f"unexpected unit for {series}: {unit!r}")
    events, skipped = [], []
    mode = FeedMode.END_OF_DAY if origin is Origin.OBSERVED else FeedMode.REPLAY
    for obs in payload.get("observations", []):
        day = date.fromisoformat(obs["d"])
        cell = obs.get(series)
        raw = cell.get("v") if isinstance(cell, dict) else None
        if raw in (None, ""):
            skipped.append(day.isoformat())
            continue
        try:
            rate = Decimal(str(raw))
        except InvalidOperation as exc:
            raise EventError(f"{series} {day}: unparseable value {raw!r}") from exc
        at = fixing_instant(day)
        events.append(
            Event(
                natural_key=f"fx:{SOURCE}:{series}:{day.isoformat()}",
                version=1,
                entity_id="USD/CAD",
                venue="BOC",
                currency="CAD",
                observed_at=at,
                available_at=at,
                ingested_at=max(ingested_at, at),
                source=SOURCE,
                source_version=source_version,
                origin=origin,
                feed_mode=mode,
                payload=FxRate(
                    "USD", "CAD", rate, f"BoC daily average ({series})", executable=False
                ),
                quality=frozenset({Quality.ASSUMED_AVAILABILITY, Quality.INDICATIVE}),
            )
        )
    return ValetBatch(events, skipped, unit)


@dataclass(frozen=True)
class IngestReport:
    stored: int
    unchanged: int
    revised: int
    skipped_missing: int
    first: str | None
    last: str | None


def ingest(store: EventStore, batch: ValetBatch) -> IngestReport:
    """Append new fixings; a changed value for an already-stored date becomes the next version."""
    stored = unchanged = revised = 0
    for ev in batch.events:
        prior = store.versions(ev.natural_key)
        if prior:
            top = prior[-1]
            assert isinstance(top.payload, FxRate) and isinstance(ev.payload, FxRate)
            if top.payload.rate == ev.payload.rate:
                unchanged += 1
                continue
            ev = replace(ev, version=top.version + 1)
            revised += 1
        store.append(ev)
        stored += 1
    days = [e.observed_at for e in batch.events]
    return IngestReport(
        stored,
        unchanged,
        revised,
        len(batch.skipped_missing),
        min(days).date().isoformat() if days else None,
        max(days).date().isoformat() if days else None,
    )


def load_recorded(raw_dir: Path, dataset: str = "boc_fxusdcad") -> tuple[str, datetime, str]:
    """Newest recorded Valet snapshot: (json text, retrieval time, snapshot id)."""
    manifests = sorted((raw_dir / "boc" / dataset).glob("*.manifest.json"))
    if not manifests:
        raise FileNotFoundError(f"no recorded {dataset} snapshot under {raw_dir}")
    best = max(manifests, key=lambda p: json.loads(p.read_text())["retrieved_at_utc"])
    meta = json.loads(best.read_text())
    text = (best.parent / meta["filename"]).read_text()
    retrieved = datetime.fromisoformat(meta["retrieved_at_utc"].replace("Z", "+00:00"))
    return text, retrieved, meta["snapshot_id"]


def fetch_live(start_date: str | None = None) -> tuple[str, datetime]:
    """One rate-limited request to the Valet API (needs network access to www.bankofcanada.ca)."""
    from axiom.data.providers.http import fetch

    url = VALET_URL.format(series=SERIES) + (f"?start_date={start_date}" if start_date else "")
    res = fetch(url, max_retries=1)
    return res.content.decode("utf-8"), datetime.now(UTC)
