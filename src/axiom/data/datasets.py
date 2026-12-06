"""Ingestion orchestration, normalized (provenance-carrying) storage, and research loaders.

Layers (reference/AXIOM_ORIGINAL.md §5): immutable raw bytes -> normalized long table with provenance ->
research panels (wide, decimal) built on demand. Normalized files are named by the raw
snapshot id so every research result can be traced back to exact bytes.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import yaml

from axiom.data import calendar as cal
from axiom.data import validation as val
from axiom.data.providers import boc, fred, french
from axiom.data.providers.http import fetch
from axiom.data.schemas import OBSERVATION_COLUMNS, AdjustmentConvention, QualityFlag
from axiom.paths import normalized_dir, raw_dir, repo_root
from axiom.storage.raw_store import RawStore, StoredSnapshot

NY = "America/New_York"


def load_catalog(path: Path | None = None) -> dict[str, Any]:
    p = path or repo_root() / "configs" / "data_sources.yaml"
    return yaml.safe_load(p.read_text())


@dataclass
class IngestResult:
    dataset: str
    snapshot_id: str
    vintage: str | None
    rows: int
    start: str
    end: str
    issues: list[dict]
    normalized_path: str
    status: str  # "ok" | "failed"


def _flags(*flags: QualityFlag) -> str:
    return "|".join(sorted(str(f) for f in flags))


def _long_from_wide(
    wide: pd.DataFrame,
    *,
    instrument_ids: list[str],
    field_name: str,
    unit: str,
    currency: str,
    exchange: str,
    event_time_utc: pd.DatetimeIndex,
    available_at_utc: pd.DatetimeIndex,
    ingested_at: datetime,
    source: str,
    dataset: str,
    dataset_version: str,
    snapshot_id: str,
    adjustment: AdjustmentConvention,
    base_flags: str,
    nominal_mask: np.ndarray | None = None,
) -> pd.DataFrame:
    n_dates, n_cols = wide.shape
    vals = wide.to_numpy(dtype=float)
    flags = np.full((n_dates, n_cols), base_flags, dtype=object)
    if nominal_mask is not None and nominal_mask.any():
        extra = "|" + str(QualityFlag.NOMINAL_EVENT_TIME)
        flags[nominal_mask, :] = flags[nominal_mask, :] + extra
    out = pd.DataFrame(
        {
            "instrument_id": np.tile(np.asarray(instrument_ids, dtype=object), n_dates),
            "session_date": np.repeat(wide.index.to_numpy(), n_cols),
            "value": vals.reshape(-1),
            "field": field_name,
            "unit": unit,
            "currency": currency,
            "exchange": exchange,
            "event_time_utc": np.repeat(event_time_utc.to_numpy(), n_cols),
            "available_at_utc": np.repeat(available_at_utc.to_numpy(), n_cols),
            "ingested_at_utc": pd.Timestamp(ingested_at),
            "source": source,
            "dataset": dataset,
            "dataset_version": dataset_version,
            "snapshot_id": snapshot_id,
            "adjustment": str(adjustment),
            "quality_flags": flags.reshape(-1),
        }
    )
    out.loc[np.isnan(out["value"].to_numpy()), "quality_flags"] += "|" + str(
        QualityFlag.MISSING_SENTINEL
    )
    return out[list(OBSERVATION_COLUMNS)]


def _write_normalized(df: pd.DataFrame, dataset: str, snapshot_id: str, meta: dict) -> Path:
    d = normalized_dir() / dataset
    d.mkdir(parents=True, exist_ok=True)
    path = d / f"{snapshot_id}.parquet"
    df.to_parquet(path, index=False)
    (d / f"{snapshot_id}.meta.json").write_text(json.dumps(meta, indent=2, default=str))
    return path


def _update_catalog(result: IngestResult) -> None:
    p = normalized_dir() / "catalog.json"
    cat_ = json.loads(p.read_text()) if p.exists() else {}
    cat_[result.dataset] = result.__dict__
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(cat_, indent=2, default=str))


def read_catalog() -> dict[str, Any]:
    p = normalized_dir() / "catalog.json"
    if not p.exists():
        raise FileNotFoundError("no normalized catalog; run `axiom ingest` first")
    return json.loads(p.read_text())


# --------------------------------------------------------------------------- French library


def normalize_french(
    snap: StoredSnapshot, spec: dict, ingested_at: datetime
) -> tuple[pd.DataFrame, dict, list]:
    text = french.unzip_single_csv(snap.read_bytes())
    ff = french.parse_french_csv(text)
    if spec["section"] == ["default"]:
        section = ff.sections[next(iter(ff.sections))]
    else:
        section = french.find_section(ff, *spec["section"])
    wide = section.frame
    issues = val.validate_return_panel(wide, spec["dataset"])
    if section.frequency == "daily":
        event, nominal = cal.close_times_utc(pd.DatetimeIndex(wide.index))
    else:  # monthly stamps: last calendar day, nominal close
        event = (
            (pd.DatetimeIndex(wide.index) + pd.Timedelta(hours=16))
            .tz_localize(NY)
            .tz_convert("UTC")
        )
        nominal = np.ones(len(wide), dtype=bool)
    prefix = spec["prefix"]
    ids = [f"{prefix}.{c.lower().replace('-', '_')}" for c in wide.columns]
    long = _long_from_wide(
        wide,
        instrument_ids=ids,
        field_name=f"{section.frequency}_simple_return",
        unit="decimal",
        currency="USD",
        exchange="CRSP_US_COMPOSITE",
        event_time_utc=event,
        # Assumption: a tradable proxy of the portfolio is observable at the session close.
        available_at_utc=event,
        ingested_at=ingested_at,
        source="kenneth_french_data_library",
        dataset=spec["dataset"],
        dataset_version=f"CRSP_{ff.vintage}" if ff.vintage else "unknown",
        snapshot_id=snap.manifest.snapshot_id,
        adjustment=AdjustmentConvention.TOTAL_RETURN,
        base_flags=_flags(QualityFlag.ASSUMED_AVAILABILITY, QualityFlag.ROUNDED_SOURCE),
        nominal_mask=nominal,
    )
    meta = {
        "vintage": ff.vintage,
        "section": section.title,
        "frequency": section.frequency,
        "columns": list(wide.columns),
        "instrument_ids": ids,
        "n_missing_sentinels": section.n_missing_sentinels,
        "header_text": ff.header_text,
        "n_nominal_event_times": int(np.asarray(nominal).sum()),
    }
    return long, meta, issues


# --------------------------------------------------------------------------- FX


def normalize_fx(
    series: pd.Series,
    *,
    snap: StoredSnapshot,
    dataset: str,
    source: str,
    fixing_hour: float,
    availability_lag: pd.Timedelta,
    ingested_at: datetime,
    instrument_id: str,
) -> tuple[pd.DataFrame, dict, list]:
    issues = val.validate_fx_series(series, dataset)
    s = series.dropna()
    wide = s.to_frame(instrument_id)
    event = (
        (pd.DatetimeIndex(wide.index) + pd.Timedelta(hours=fixing_hour))
        .tz_localize(NY)
        .tz_convert("UTC")
    )
    avail = event + availability_lag
    long = _long_from_wide(
        wide,
        instrument_ids=[instrument_id],
        field_name="fx_rate",
        unit="CAD_per_USD",
        currency="CAD",
        exchange="OTC_FX",
        event_time_utc=pd.DatetimeIndex(event),
        available_at_utc=pd.DatetimeIndex(avail),
        ingested_at=ingested_at,
        source=source,
        dataset=dataset,
        dataset_version=f"retrieved_{ingested_at.date()}",
        snapshot_id=snap.manifest.snapshot_id,
        adjustment=AdjustmentConvention.FX_LEVEL,
        base_flags=_flags(QualityFlag.ASSUMED_AVAILABILITY),
    )
    meta = {"n_obs": len(s), "n_missing_dates": int(series.isna().sum())}
    return long, meta, issues


# --------------------------------------------------------------------------- orchestration


def ingest_all(
    *, catalog: dict | None = None, store: RawStore | None = None, only: list[str] | None = None
) -> list[IngestResult]:
    catalog = catalog or load_catalog()
    store = store or RawStore(raw_dir())
    results: list[IngestResult] = []

    def finish(
        dataset: str, snap: StoredSnapshot, long: pd.DataFrame, meta: dict, issues: list
    ) -> None:
        crit = [i for i in issues if i.severity == val.Severity.CRITICAL]
        status = "failed" if crit else "ok"
        meta = {
            **meta,
            "snapshot": snap.manifest.model_dump(mode="json"),
            "issues": [i.to_dict() for i in issues],
            "status": status,
        }
        path = _write_normalized(long, dataset, snap.manifest.snapshot_id, meta)
        dates = pd.to_datetime(long["session_date"])
        r = IngestResult(
            dataset,
            snap.manifest.snapshot_id,
            meta.get("vintage"),
            len(long),
            str(dates.min().date()),
            str(dates.max().date()),
            [i.to_dict() for i in issues],
            str(path),
            status,
        )
        _update_catalog(r)
        results.append(r)

    for spec in catalog.get("french", []):
        if only and spec["dataset"] not in only:
            continue
        url = french.url_for(spec["file"])
        res = fetch(url, expect_binary=True)
        now = datetime.now(UTC)
        snap = store.put(
            res.content,
            source="french",
            dataset=spec["dataset"],
            url=url,
            http_status=res.status,
            extension="zip",
            content_type=res.content_type,
            last_modified=res.last_modified,
            etag=res.etag,
            retrieved_at_utc=now,
        )
        long, meta, issues = normalize_french(snap, spec, now)
        finish(spec["dataset"], snap, long, meta, issues)

    for spec in catalog.get("fred", []):
        if only and spec["dataset"] not in only:
            continue
        url = fred.url_for(spec["series"])
        res = fetch(url)
        now = datetime.now(UTC)
        snap = store.put(
            res.content,
            source="fred",
            dataset=spec["dataset"],
            url=url,
            http_status=res.status,
            extension="csv",
            content_type=res.content_type,
            last_modified=res.last_modified,
            etag=res.etag,
            retrieved_at_utc=now,
        )
        s = fred.parse_fred_csv(snap.read_bytes().decode("utf-8"), spec["series"])
        # H.10 noon NY buying rates are published weekly: assume availability 7 days later.
        long, meta, issues = normalize_fx(
            s,
            snap=snap,
            dataset=spec["dataset"],
            source="fred_h10",
            fixing_hour=12,
            availability_lag=pd.Timedelta(days=7),
            ingested_at=now,
            instrument_id="fx.usdcad.fred_h10_noon",
        )
        finish(spec["dataset"], snap, long, meta, issues)

    for spec in catalog.get("boc", []):
        if only and spec["dataset"] not in only:
            continue
        url = boc.url_for(spec["series"])
        res = fetch(url)
        now = datetime.now(UTC)
        snap = store.put(
            res.content,
            source="boc",
            dataset=spec["dataset"],
            url=url,
            http_status=res.status,
            extension="json",
            content_type=res.content_type,
            last_modified=res.last_modified,
            etag=res.etag,
            retrieved_at_utc=now,
        )
        s = boc.parse_valet_json(snap.read_bytes().decode("utf-8"), spec["series"])
        hour = 16.5 if spec["series"] == "FXUSDCAD" else 12.5
        long, meta, issues = normalize_fx(
            s,
            snap=snap,
            dataset=spec["dataset"],
            source="bank_of_canada_valet",
            fixing_hour=hour,
            availability_lag=pd.Timedelta(0),
            ingested_at=now,
            instrument_id=f"fx.usdcad.boc_{spec['series'].lower()}",
        )
        finish(spec["dataset"], snap, long, meta, issues)
    return results


# --------------------------------------------------------------------------- loaders


@dataclass(frozen=True)
class Panel:
    """Wide research panel plus the provenance needed to cite it."""

    data: pd.DataFrame
    dataset: str
    snapshot_id: str
    dataset_version: str
    meta: dict


def load_panel(
    dataset: str, snapshot_id: str | None = None, *, allow_failed: bool = False
) -> Panel:
    cat_ = read_catalog()
    if dataset not in cat_:
        raise KeyError(f"dataset {dataset} not ingested")
    entry = cat_[dataset]
    sid = snapshot_id or entry["snapshot_id"]
    d = normalized_dir() / dataset
    meta = json.loads((d / f"{sid}.meta.json").read_text())
    if meta.get("status") != "ok" and not allow_failed:
        raise val.DataQualityError(
            [
                val.QualityIssue(
                    val.Severity.CRITICAL,
                    "DATASET_FAILED_QC",
                    f"{dataset}/{sid} failed quality checks",
                )
            ]
        )
    long = pd.read_parquet(d / f"{sid}.parquet")
    wide = long.pivot(index="session_date", columns="instrument_id", values="value")
    wide.index = pd.DatetimeIndex(wide.index, name="date")
    order = meta.get("instrument_ids")
    if order:
        wide = wide[[c for c in order if c in wide.columns]]
    version = str(long["dataset_version"].iloc[0])
    return Panel(wide.sort_index(), dataset, sid, version, meta)
