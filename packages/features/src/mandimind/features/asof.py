"""Leakage-safe joins: a feature row is visible at date t only if its ``available_on`` <= t.

Every exogenous table carries ``available_on``:

- prices: the trading date itself (Agmarknet publishes same/next day; models forecast from the
  close of the origin date),
- weather: date + archive lag (ERA5, ~5 days),
- NDVI: composite end + processing lag,
- policy events (M4): ``announced_date``.

``asof_join`` attaches, to each left row, the latest right row whose ``available_on`` is on or
before the left ``date`` (within ``by`` groups). It never looks forward. ``assert_no_future``
re-checks a joined frame and is used in tests and pipeline guards.
"""

from __future__ import annotations

from datetime import timedelta

import polars as pl


class LeakageError(AssertionError):
    pass


def asof_join(
    left: pl.DataFrame,
    right: pl.DataFrame,
    *,
    by_left: list[str] | None = None,
    by_right: list[str] | None = None,
    left_on: str = "date",
    right_on: str = "available_on",
    suffix: str = "_feat",
    tolerance: timedelta | None = None,
) -> pl.DataFrame:
    """Backward as-of join on ``left_on`` >= ``right_on``. Keeps ``right_on`` as ``<right_on><suffix>``
    so callers (and ``assert_no_future``) can see when each value became known."""
    r = right.rename({right_on: f"{right_on}{suffix}"}).sort(f"{right_on}{suffix}")
    return left.sort(left_on).join_asof(
        r,
        left_on=left_on,
        right_on=f"{right_on}{suffix}",
        by_left=by_left,
        by_right=by_right,
        strategy="backward",
        tolerance=tolerance,
        suffix=suffix,
        check_sortedness=False,
    )


def assert_no_future(
    joined: pl.DataFrame, *, date_col: str = "date", available_col: str = "available_on_feat"
) -> None:
    bad = joined.filter(pl.col(available_col) > pl.col(date_col))
    if bad.height:
        raise LeakageError(f"{bad.height} rows use a feature that was not yet available")
