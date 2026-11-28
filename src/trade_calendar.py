"""A-share trading-day calendar (Sina via AKShare), cached locally; falls back to weekdays."""
from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone

import pandas as pd

from .config import CACHE_DIR, ensure_dirs

log = logging.getLogger(__name__)
CAL_FILE = CACHE_DIR / "trade_calendar.csv"
CN_TZ = timezone(timedelta(hours=8))
# 申万等收盘后定稿；同花顺 today.js 盘中即可取到当日 K，不必等这个点。
DATA_READY_HOUR = 16


def trading_days(refresh: bool = False) -> pd.DatetimeIndex:
    ensure_dirs()
    if CAL_FILE.exists() and not refresh:
        cal = pd.read_csv(CAL_FILE, parse_dates=["trade_date"])["trade_date"]
        if cal.max() >= pd.Timestamp.today().normalize():
            return pd.DatetimeIndex(cal)
    try:
        import akshare as ak

        cal = pd.to_datetime(ak.tool_trade_date_hist_sina()["trade_date"])
        pd.DataFrame({"trade_date": cal}).to_csv(CAL_FILE, index=False)
        return pd.DatetimeIndex(cal)
    except Exception as e:  # noqa: BLE001
        log.warning("trade calendar download failed (%s); using weekdays", e)
        if CAL_FILE.exists():
            return pd.DatetimeIndex(pd.read_csv(CAL_FILE, parse_dates=["trade_date"])["trade_date"])
        return pd.bdate_range("2020-01-01", pd.Timestamp.today() + pd.Timedelta(days=30))


def latest_complete_trading_day(
    now: datetime | None = None,
    *,
    require_close: bool = True,
    ready_hour: int = DATA_READY_HOUR,
) -> pd.Timestamp:
    """最近可用交易日。

    ``require_close=True``（默认）：未到 ``ready_hour`` 前不把「今天」算进去（适合收盘定稿源）。
    ``require_close=False``：只要日历上是交易日就把今天算进去（适合同花顺 today.js 等盘中源）。
    """
    now = now or datetime.now(CN_TZ)
    today = pd.Timestamp(now.date())
    cal = trading_days()
    cursor = today
    if require_close and now.hour < int(ready_hour):
        cursor = today - pd.Timedelta(days=1)
    past = cal[cal <= cursor]
    return past.max() if len(past) else cursor
