"""Bank of Canada Valet API adapter (open data; see https://www.bankofcanada.ca/terms/)."""

from __future__ import annotations

import json

import numpy as np
import pandas as pd

BASE_URL = "https://www.bankofcanada.ca/valet/observations/"


def url_for(series_id: str, start_date: str | None = None) -> str:
    if not series_id.replace("_", "").isalnum():
        raise ValueError(f"invalid Valet series id {series_id!r}")
    url = f"{BASE_URL}{series_id}/json"
    if start_date:
        url += f"?start_date={start_date}"
    return url


def parse_valet_json(text: str, series_id: str) -> pd.Series:
    payload = json.loads(text)
    if "observations" not in payload:
        raise ValueError(f"Valet payload missing observations: {str(payload)[:200]}")
    dates, vals = [], []
    for obs in payload["observations"]:
        dates.append(obs["d"])
        cell = obs.get(series_id)
        v = cell.get("v") if isinstance(cell, dict) else None
        vals.append(float(v) if v not in (None, "") else np.nan)
    idx = pd.DatetimeIndex(pd.to_datetime(dates, format="%Y-%m-%d"), name="date")
    s = pd.Series(np.asarray(vals, dtype=float), index=idx, name=series_id).sort_index()
    if s.index.has_duplicates:
        raise ValueError(f"Valet series {series_id} has duplicate dates")
    return s
