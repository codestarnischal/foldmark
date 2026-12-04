"""Chronological walk-forward splits with purging and embargo (for models with fitted parameters).

Labels are assumed to span ``label_horizon`` sessions: the label of row ``i`` uses information
from rows ``(i, i + label_horizon]``. A training row ``i`` is *purged* if its label window
overlaps the test block, and rows within ``embargo`` sessions after a test block are excluded
from later training sets (relevant when training sets may follow test blocks; with purely
expanding-forward training this is a no-op but is kept explicit).
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np


@dataclass(frozen=True)
class Split:
    train: np.ndarray
    test: np.ndarray


def purged_walk_forward(
    n: int,
    *,
    label_horizon: int,
    min_train: int,
    test_size: int,
    embargo: int = 0,
    expanding: bool = True,
    max_train: int | None = None,
) -> list[Split]:
    if min(label_horizon, min_train, test_size) < 1 or embargo < 0:
        raise ValueError("invalid split parameters")
    splits: list[Split] = []
    start = min_train
    while start < n:
        stop = min(start + test_size, n)
        test = np.arange(start, stop)
        # Training rows must have their whole label window strictly before the test block:
        # i + label_horizon < start  <=>  i <= start - label_horizon - 1.
        last_train = start - label_horizon - 1
        first_train = 0 if expanding else max(0, last_train + 1 - (max_train or min_train))
        if max_train is not None:
            first_train = max(first_train, last_train + 1 - max_train)
        train = np.arange(first_train, last_train + 1)
        if embargo and splits:
            # exclude rows within `embargo` after any earlier test block (only matters if
            # training could include rows after a test block, e.g. non-anchored schemes)
            mask = np.ones(len(train), dtype=bool)
            for s in splits:
                hi = s.test[-1]
                mask &= ~((train > hi) & (train <= hi + embargo))
            train = train[mask]
        if len(train) > 0:
            splits.append(Split(train, test))
        start = stop
    return splits


def assert_no_label_overlap(split: Split, label_horizon: int) -> None:
    """Raise if any training label window reaches into the test block."""
    if len(split.train) == 0:
        return
    if split.train.max() + label_horizon >= split.test.min():
        raise AssertionError("training label window overlaps test block (leakage)")
