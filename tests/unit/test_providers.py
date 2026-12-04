"""Parsers on SYNTHETIC provider payloads (formats mirror the real providers)."""

import io
import json
import zipfile

import numpy as np
import pandas as pd
import pytest

from axiom.data.providers import boc, fred, french

FRENCH_SYNTHETIC = """This file was created by CMPT_IND_RETS using the 202609 CRSP database.
It contains value- and equal-weighted returns for 2 industry portfolios.

Missing data are indicated by -99.99 or -999.


  Average Value Weighted Returns -- Daily
,AAA,BBB
19260701,   1.00,  -0.50
19260702,   -99.99,   2.00
19260706,   0.00,  -999

  Average Equal Weighted Returns -- Daily
,AAA,BBB
19260701,   0.10,   0.20
19260702,   0.30,   0.40
19260706,   0.50,   0.60

Copyright 2026 Eugene F. Fama and Kenneth R. French
"""


def test_french_parse_sections_units_and_sentinels():
    ff = french.parse_french_csv(FRENCH_SYNTHETIC)
    assert ff.vintage == "202609"
    vw = french.find_section(ff, "value", "weighted", "daily")
    assert vw.frequency == "daily"
    assert list(vw.frame.columns) == ["AAA", "BBB"]
    assert vw.frame.iloc[0, 0] == pytest.approx(0.01)
    assert vw.frame.iloc[0, 1] == pytest.approx(-0.005)
    assert np.isnan(vw.frame.iloc[1, 0]) and np.isnan(vw.frame.iloc[2, 1])
    assert vw.n_missing_sentinels == 2
    assert vw.frame.index[2] == pd.Timestamp("1926-07-06")
    ew = french.find_section(ff, "equal", "daily")
    assert ew.frame.iloc[2, 1] == pytest.approx(0.006)


def test_french_monthly_dates_are_month_end():
    text = "x\n\n  Average Value Weighted Returns -- Monthly\n,A\n192607,  1.00\n192608,  2.00\n"
    s = french.find_section(french.parse_french_csv(text), "monthly")
    assert list(s.frame.index) == [pd.Timestamp("1926-07-31"), pd.Timestamp("1926-08-31")]


def test_french_unzip_requires_single_csv():
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("a.csv", FRENCH_SYNTHETIC)
    assert "CRSP" in french.unzip_single_csv(buf.getvalue())
    buf2 = io.BytesIO()
    with zipfile.ZipFile(buf2, "w") as zf:
        zf.writestr("a.csv", "x")
        zf.writestr("b.csv", "y")
    with pytest.raises(ValueError):
        french.unzip_single_csv(buf2.getvalue())


def test_french_rejects_ragged_rows():
    bad = "  Average Value Weighted Returns -- Daily\n,A,B\n19260701, 1.0\n"
    with pytest.raises(ValueError):
        french.parse_french_csv(bad)


def test_fred_parse_missing_and_order():
    text = "observation_date,DEXCAUS\n2020-01-01,\n2020-01-02,1.30\n2020-01-03,.\n2020-01-06,1.31\n"
    s = fred.parse_fred_csv(text, "DEXCAUS")
    assert s.isna().sum() == 2 and s.iloc[1] == pytest.approx(1.30)
    with pytest.raises(ValueError):
        fred.parse_fred_csv("observation_date,X\n2020-01-02,1\n2020-01-01,2\n", "X")
    with pytest.raises(ValueError):
        fred.url_for("BAD;ID")


def test_valet_parse():
    payload = {
        "observations": [
            {"d": "2017-01-04", "FXUSDCAD": {"v": "1.3"}},
            {"d": "2017-01-03", "FXUSDCAD": {"v": "1.35"}},
            {"d": "2017-01-05"},
        ]
    }
    s = boc.parse_valet_json(json.dumps(payload), "FXUSDCAD")
    assert s.index.is_monotonic_increasing
    assert s.iloc[0] == pytest.approx(1.35) and np.isnan(s.iloc[2])
