"""FRED (Federal Reserve Bank of St. Louis) graph CSV adapter — no API key required.

Endpoint: https://fred.stlouisfed.org/graph/fredgraph.csv?id=<SERIES>
Missing observations appear as empty strings or '.'.
"""

from __future__ import annotations

import io

import pandas as pd

BASE_URL = "https://fred.stlouisfed.org/graph/fredgraph.csv?id="


def url_for(series_id: str) -> str:
    if not series_id.replace("_", "").isalnum():
        raise ValueError(f"invalid FRED series id {series_id!r}")
    return BASE_URL + series_id


def parse_fred_csv(text: str, series_id: str) -> pd.Series:
    df = pd.read_csv(io.StringIO(text), dtype=str)
    date_col = df.columns[0]
    if series_id not in df.columns:
        raise ValueError(f"column {series_id} not in FRED CSV columns {list(df.columns)}")
    values = pd.to_numeric(df[series_id].replace({".": None, "": None}), errors="coerce")
    idx = pd.DatetimeIndex(pd.to_datetime(df[date_col], format="%Y-%m-%d"), name="date")
    s = pd.Series(values.to_numpy(dtype=float), index=idx, name=series_id)
    if not s.index.is_monotonic_increasing or s.index.has_duplicates:
        raise ValueError(f"FRED series {series_id} has unsorted or duplicate dates")
    return s
