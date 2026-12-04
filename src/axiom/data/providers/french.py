"""Kenneth R. French Data Library adapter (Dartmouth / Tuck).

Files are ZIP archives containing one CSV with several titled sections, e.g.::

    This file was created using the 202609 CRSP database.
    ...
      Average Value Weighted Returns -- Daily
    ,NoDur,Durbl,...
    19260701,   0.02,  -0.28, ...

Values are percentages rounded to 2 decimals; -99.99 / -999 denote missing.
The adapter returns sections as DataFrames of *decimal* simple returns indexed by date.

Data are research proxies (academic portfolios), not directly tradable instruments.
"""

from __future__ import annotations

import io
import re
import zipfile
from dataclasses import dataclass

import numpy as np
import pandas as pd

BASE_URL = "https://mba.tuck.dartmouth.edu/pages/faculty/ken.french/ftp/"

MISSING_SENTINELS = (-99.99, -999.0)
_DATA_LINE = re.compile(r"^\s*(\d{4}|\d{6}|\d{8})\s*,")
_VINTAGE = re.compile(r"using the (\d{6}) CRSP database", re.IGNORECASE)


@dataclass(frozen=True)
class FrenchSection:
    title: str
    frame: pd.DataFrame  # decimal values, NaN for missing
    n_missing_sentinels: int
    frequency: str  # "daily" | "monthly" | "annual"


@dataclass(frozen=True)
class FrenchFile:
    vintage: str | None  # e.g. "202609" (CRSP database vintage)
    header_text: str
    sections: dict[str, FrenchSection]


def url_for(filename: str) -> str:
    return BASE_URL + filename


def unzip_single_csv(data: bytes) -> str:
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        names = [n for n in zf.namelist() if n.lower().endswith(".csv")]
        if len(names) != 1:
            raise ValueError(f"expected exactly one CSV in archive, found {names}")
        raw = zf.read(names[0])
    return raw.decode("latin-1")


def _parse_date(token: str) -> tuple[pd.Timestamp, str]:
    token = token.strip()
    if len(token) == 8:
        return pd.Timestamp(year=int(token[:4]), month=int(token[4:6]), day=int(token[6:])), "daily"
    if len(token) == 6:
        # Monthly observations are stamped at calendar month end.
        ts = pd.Timestamp(year=int(token[:4]), month=int(token[4:6]), day=1) + pd.offsets.MonthEnd(
            0
        )
        return ts, "monthly"
    if len(token) == 4:
        return pd.Timestamp(year=int(token), month=12, day=31), "annual"
    raise ValueError(f"unrecognised date token {token!r}")


def parse_french_csv(text: str, percent: bool = True) -> FrenchFile:
    lines = text.splitlines()
    vintage_match = _VINTAGE.search(text[:2000])
    vintage = vintage_match.group(1) if vintage_match else None

    sections: dict[str, FrenchSection] = {}
    header_lines: list[str] = []
    i = 0
    first_header_seen = False
    while i < len(lines):
        line = lines[i]
        if line.startswith(",") and i + 1 < len(lines) and _DATA_LINE.match(lines[i + 1]):
            first_header_seen = True
            columns = [c.strip() for c in line.split(",")[1:]]
            # Title: nearest preceding non-blank line within 3 lines that is not a data line.
            title = "default"
            for j in range(i - 1, max(i - 4, -1), -1):
                cand = lines[j].strip()
                if cand and not _DATA_LINE.match(lines[j]):
                    title = cand
                    break
            rows: list[tuple[pd.Timestamp, list[float]]] = []
            freq = None
            i += 1
            while i < len(lines) and _DATA_LINE.match(lines[i]):
                parts = [p.strip() for p in lines[i].split(",")]
                ts, f = _parse_date(parts[0])
                if freq is None:
                    freq = f
                elif f != freq:
                    raise ValueError(f"mixed frequencies inside section {title!r}")
                vals = [float(p) if p not in ("", ".") else np.nan for p in parts[1:]]
                if len(vals) != len(columns):
                    raise ValueError(
                        f"row width {len(vals)} != header width {len(columns)} in {title!r}"
                    )
                rows.append((ts, vals))
                i += 1
            arr = np.array([r[1] for r in rows], dtype=float)
            sentinel_mask = np.zeros_like(arr, dtype=bool)
            for s in MISSING_SENTINELS:
                sentinel_mask |= np.isclose(arr, s)
            arr[sentinel_mask] = np.nan
            if percent:
                arr = arr / 100.0
            frame = pd.DataFrame(
                arr, index=pd.DatetimeIndex([r[0] for r in rows], name="date"), columns=columns
            )
            key = title
            k = 2
            while key in sections:  # disambiguate repeated titles
                key = f"{title} #{k}"
                k += 1
            sections[key] = FrenchSection(
                title=key,
                frame=frame,
                n_missing_sentinels=int(sentinel_mask.sum()),
                frequency=freq or "unknown",
            )
            continue
        if not first_header_seen:
            header_lines.append(line)
        i += 1
    if not sections:
        raise ValueError("no data sections found in French library file")
    return FrenchFile(
        vintage=vintage, header_text="\n".join(header_lines).strip(), sections=sections
    )


def find_section(ff: FrenchFile, *keywords: str) -> FrenchSection:
    """Return the unique section whose title contains all keywords (case-insensitive)."""
    hits = [s for t, s in ff.sections.items() if all(k.lower() in t.lower() for k in keywords)]
    if len(hits) != 1:
        raise KeyError(f"expected one section matching {keywords}, got {[h.title for h in hits]}")
    return hits[0]
