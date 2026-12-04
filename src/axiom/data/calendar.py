"""Exchange-calendar utilities.

Session dates are naive exchange-local dates. Close instants come from ``exchange_calendars``
when the date is a modelled session (handles early closes and DST); otherwise a nominal
16:00 America/New_York close is used and must be flagged ``NOMINAL_EVENT_TIME``.
"""

from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache

import exchange_calendars as xc
import numpy as np
import pandas as pd


@lru_cache(maxsize=8)
def get_calendar(code: str, start: str) -> xc.ExchangeCalendar:
    return xc.get_calendar(code, start=start)


def close_times_utc(
    dates: pd.DatetimeIndex, exchange: str = "XNYS", nominal_tz: str = "America/New_York"
) -> tuple[pd.DatetimeIndex, np.ndarray]:
    """Return (UTC close instants, boolean mask of dates whose time is nominal)."""
    dates = pd.DatetimeIndex(dates).normalize()
    start = str(max(dates.min(), pd.Timestamp("1926-01-01")).date())
    cal = get_calendar(exchange, start)
    closes = cal.closes  # Series indexed by session -> UTC close
    known = dates.isin(closes.index)
    nominal = (dates + pd.Timedelta(hours=16)).tz_localize(nominal_tz).tz_convert("UTC")
    out = pd.Series(nominal, index=dates)
    if known.any():
        out[known] = closes.reindex(dates[known]).to_numpy()
    return pd.DatetimeIndex(out.to_numpy()).tz_convert("UTC"), ~known


@dataclass(frozen=True)
class CalendarComparison:
    exchange: str
    start: pd.Timestamp
    end: pd.Timestamp
    n_data_sessions: int
    n_calendar_sessions: int
    in_data_not_calendar: list[pd.Timestamp]
    in_calendar_not_data: list[pd.Timestamp]


def compare_to_calendar(
    dates: pd.DatetimeIndex, exchange: str = "XNYS", start: str = "1990-01-01"
) -> CalendarComparison:
    """Compare observed data sessions with the modelled exchange calendar over [start, last]."""
    dates = pd.DatetimeIndex(dates).normalize()
    s = pd.Timestamp(start)
    d = dates[dates >= s]
    cal = get_calendar(exchange, start)
    sessions = cal.sessions
    sessions = sessions[(sessions >= s) & (sessions <= d.max())]
    sessions = pd.DatetimeIndex(sessions).tz_localize(None) if sessions.tz else sessions
    return CalendarComparison(
        exchange=exchange,
        start=s,
        end=d.max(),
        n_data_sessions=len(d),
        n_calendar_sessions=len(sessions),
        in_data_not_calendar=list(d.difference(sessions)),
        in_calendar_not_data=list(sessions.difference(d)),
    )


def month_end_sessions(dates: pd.DatetimeIndex, exchange: str | None = "XNYS") -> pd.DatetimeIndex:
    """Last observed session of each *complete* calendar month (monthly decision dates).

    Month-end status comes from the scheduled exchange calendar, which is knowable in advance;
    an unscheduled closure on the last scheduled day of a month is a documented limitation.
    The final month in ``dates`` is kept only if its last observed session is the scheduled last
    session of that month (exchange calendar if available, else the last weekday), so a sample
    ending mid-month does not create a spurious month-end decision.
    """
    dates = pd.DatetimeIndex(dates)
    if len(dates) == 0:
        return pd.DatetimeIndex([], name="date")
    s = pd.Series(dates, index=dates)
    last = pd.DatetimeIndex(s.groupby([dates.year, dates.month]).max().to_numpy(), name="date")
    final = last[-1]
    month_end = final + pd.offsets.MonthEnd(0)
    scheduled_last: pd.Timestamp | None = None
    if exchange is not None and final >= pd.Timestamp("1953-01-01"):
        try:
            c = get_calendar(exchange, str((final - pd.Timedelta(days=40)).date()))
            sess = c.sessions
            sess = sess[(sess >= final.replace(day=1)) & (sess <= month_end)]
            if len(sess):
                scheduled_last = (
                    pd.Timestamp(sess[-1]).tz_localize(None) if sess.tz else pd.Timestamp(sess[-1])
                )
        except Exception:  # calendar unavailable for this range: fall back to weekdays
            scheduled_last = None
    if scheduled_last is None:
        scheduled_last = pd.bdate_range(final.replace(day=1), month_end)[-1]
    if final < scheduled_last:
        last = last[:-1]
    return last
