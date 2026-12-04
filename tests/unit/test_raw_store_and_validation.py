import numpy as np
import pandas as pd
import pytest

from axiom.data import validation as val
from axiom.storage.raw_store import IntegrityError, RawStore


def test_raw_store_is_content_addressed_and_idempotent(tmp_path):
    st = RawStore(tmp_path)
    a = st.put(b"hello", source="s", dataset="d", url="u", http_status=200, extension="csv")
    b = st.put(b"hello", source="s", dataset="d", url="u", http_status=200, extension="csv")
    c = st.put(b"world", source="s", dataset="d", url="u", http_status=200, extension="csv")
    assert a.manifest.snapshot_id == b.manifest.snapshot_id != c.manifest.snapshot_id
    assert len(st.list("s", "d")) == 2
    assert st.verify_all() == []


def test_raw_store_detects_tampering(tmp_path):
    st = RawStore(tmp_path)
    snap = st.put(b"hello", source="s", dataset="d", url="u", http_status=200, extension="csv")
    snap.path.chmod(0o644)
    snap.path.write_bytes(b"HELLO")
    assert st.verify_all()  # non-empty problem list
    with pytest.raises(IntegrityError):
        st.get("s", "d", snap.manifest.snapshot_id).read_bytes()


def test_return_panel_checks():
    idx = pd.bdate_range("2000-01-03", periods=8)
    df = pd.DataFrame(
        {
            "a": [0.01, 0.0, 0.0, 0.0, 0.0, 0.0, 0.02, -1.0],
            "b": [0.3, np.nan, 0.0, 0.01, 0.02, 0.0, 0.0, 0.0],
        },
        index=idx,
    )
    codes = {i.code: i for i in val.validate_return_panel(df, "x", stale_run_length=5)}
    assert codes["RETURN_LE_MINUS_100PCT"].severity == val.Severity.CRITICAL
    assert codes["EXTREME_RETURNS"].count == 2  # +30% and -100%
    assert codes["MISSING_VALUES"].count == 1
    assert codes["STALE_RUNS"].count == 1  # a: five zeros in a row
    with pytest.raises(val.DataQualityError):
        val.raise_if_critical(list(codes.values()))


def test_duplicate_and_unsorted_index_are_critical():
    idx = pd.DatetimeIndex(["2000-01-04", "2000-01-03", "2000-01-03"])
    issues = val.check_index(idx, "x")
    assert {i.code for i in issues} == {"DUPLICATE_DATES", "UNSORTED_DATES"}


def test_fx_checks_and_cross_check():
    idx = pd.bdate_range("2020-01-01", periods=5)
    s = pd.Series([1.30, 1.31, 1.45, 1.44, 5.0], index=idx)
    codes = {i.code for i in val.validate_fx_series(s, "fx")}
    assert {"FX_JUMPS", "FX_OUT_OF_RANGE"} <= codes
    a = pd.Series([1.0, 1.0, 1.0], index=idx[:3])
    b = pd.Series([1.001, 1.0, 0.999], index=idx[:3])
    cc = val.cross_check(a, b, "t", tolerance=0.002)
    assert cc.n_overlap == 3 and cc.passed


def test_daily_vs_monthly_compounding():
    idx = pd.DatetimeIndex(["2000-01-03", "2000-01-04", "2000-02-01"])
    daily = pd.DataFrame({"x": [0.1, 0.1, 0.05]}, index=idx)
    monthly = pd.DataFrame(
        {"x": [0.21, 0.05]}, index=pd.DatetimeIndex(["2000-01-31", "2000-02-29"])
    )
    d = val.daily_vs_monthly(daily, monthly)
    assert np.allclose(d["x"].to_numpy(), 0.0)
