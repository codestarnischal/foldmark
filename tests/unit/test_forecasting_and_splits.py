import numpy as np
import pytest
from scipy import integrate

from axiom.forecasting.distributions import LocationScale, interval_coverage, pit_histogram
from axiom.stats.splits import assert_no_label_overlap, purged_walk_forward


def numeric_crps(dist: LocationScale, y: float) -> float:
    f = lambda x: (dist.cdf(np.array([x]))[0] - (1.0 if y <= x else 0.0)) ** 2  # noqa: E731
    lo, hi = float(dist.ppf(1e-9)[0]), float(dist.ppf(1 - 1e-9)[0])
    a, _ = integrate.quad(f, lo - 50, y, limit=400)
    b, _ = integrate.quad(f, y, hi + 50, limit=400)
    return a + b


@pytest.mark.parametrize("df", [None, 3.0, 5.0, 30.0])
@pytest.mark.parametrize("y", [-0.3, 0.0, 0.05, 0.4])
def test_crps_closed_form_matches_integration(df, y):
    d = LocationScale(np.array([0.02]), np.array([0.1]), df)
    assert d.crps(np.array([y]))[0] == pytest.approx(numeric_crps(d, y), rel=1e-4, abs=1e-7)


def test_scores_reward_calibration():
    rng = np.random.default_rng(0)
    y = rng.standard_t(5, size=20000) * 0.02
    good = LocationScale(np.zeros_like(y), np.full_like(y, 0.02), 5.0)
    wide = LocationScale(np.zeros_like(y), np.full_like(y, 0.06), 5.0)
    assert good.logpdf(y).mean() > wide.logpdf(y).mean()
    assert good.crps(y).mean() < wide.crps(y).mean()
    assert interval_coverage(good, y, 0.9) == pytest.approx(0.9, abs=0.01)
    h = pit_histogram(good, y)
    assert np.all(np.abs(h - 0.1) < 0.015)


def test_invalid_distribution():
    with pytest.raises(ValueError):
        LocationScale(np.array([0.0]), np.array([0.0]))
    with pytest.raises(ValueError):
        LocationScale(np.array([0.0]), np.array([1.0]), df=1.0)


@pytest.mark.parametrize("h", [1, 5, 20])
def test_purged_walk_forward_has_no_label_overlap(h):
    splits = purged_walk_forward(1000, label_horizon=h, min_train=200, test_size=50, embargo=5)
    assert splits and splits[0].test[0] == 200
    covered = np.concatenate([s.test for s in splits])
    assert np.array_equal(covered, np.arange(200, 1000))  # every row tested exactly once
    for s in splits:
        assert_no_label_overlap(s, h)
        assert s.train.max() == s.test.min() - h - 1


def test_rolling_window_bounds():
    splits = purged_walk_forward(
        500, label_horizon=1, min_train=100, test_size=100, expanding=False, max_train=100
    )
    for s in splits:
        assert len(s.train) <= 100


def test_overlap_detector_catches_leak():
    from axiom.stats.splits import Split

    with pytest.raises(AssertionError):
        assert_no_label_overlap(Split(np.arange(0, 100), np.arange(100, 120)), 5)
