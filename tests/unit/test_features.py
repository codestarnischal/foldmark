import numpy as np
import pandas as pd
import pytest

from axiom.data.calendar import month_end_sessions
from axiom.features.returns import log_returns, realized_volatility, trailing_return


def _setup(g=0.001, n=400):
    idx = pd.bdate_range("2001-01-01", periods=n)
    r = np.full((n, 2), g)
    r[:, 1] = 0.0
    me = np.searchsorted(idx, month_end_sessions(idx))
    return idx, np.log1p(r), me


def test_trailing_return_exact_on_constant_growth():
    _idx, lr, me = _setup()
    k = 14  # decision at the 15th month end
    pos = me[k]
    hist, mep = lr[: pos + 1], me[: k + 1]
    got = trailing_return(hist, mep, 12, 0)
    n_sessions = me[k] - me[k - 12]
    assert got[0] == pytest.approx(1.001**n_sessions - 1)
    assert got[1] == pytest.approx(0.0)
    got_skip = trailing_return(hist, mep, 12, 1)
    assert got_skip[0] == pytest.approx(1.001 ** (me[k - 1] - me[k - 13]) - 1)


def test_trailing_return_insufficient_history_is_nan():
    _idx, lr, me = _setup()
    k = 5
    assert np.isnan(trailing_return(lr[: me[k] + 1], me[: k + 1], 12, 0)).all()


def test_trailing_return_requires_decision_row_last():
    _idx, lr, me = _setup()
    with pytest.raises(ValueError):
        trailing_return(lr, me[:14], 12, 0)


def test_trailing_return_nan_in_window_propagates():
    _idx, lr, me = _setup()
    lr = lr.copy()
    lr[me[10] + 3, 0] = np.nan
    k = 14
    got = trailing_return(lr[: me[k] + 1], me[: k + 1], 12, 0)
    assert np.isnan(got[0]) and np.isfinite(got[1])


def test_causality_future_rows_do_not_matter():
    _idx, lr, me = _setup()
    k = 14
    a = trailing_return(lr[: me[k] + 1], me[: k + 1], 6, 1)
    lr2 = lr.copy()
    lr2[me[k] + 1 :] = 5.0
    b = trailing_return(lr2[: me[k] + 1], me[: k + 1], 6, 1)
    assert np.array_equal(a, b)


def test_log_returns_reject_impossible():
    with pytest.raises(ValueError):
        log_returns(np.array([0.1, -1.0]))


def test_realized_vol():
    x = np.log1p(np.array([[0.01], [-0.01], [0.01], [-0.01]]))
    assert realized_volatility(x, 4)[0] == pytest.approx(np.std(x, ddof=1))
    assert np.isnan(realized_volatility(x, 5)[0])
