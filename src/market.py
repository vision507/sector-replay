"""Market breadth helpers: 上证指数涨跌幅 + 沪深涨跌家数 + 大盘/小盘指数 K 线.

Uses Sina / legu endpoints (avoid Eastmoney push2 rate limits).
Failures return empty dicts so the UI can degrade gracefully offline.
"""
from __future__ import annotations

import logging
from typing import Any

import pandas as pd

log = logging.getLogger(__name__)

# 板块对照用：上证 + 大盘（沪深300）+ 小盘（中证1000）
INDEX_BENCHMARKS: tuple[tuple[str, str], ...] = (
    ("sh000001", "上证指数"),
    ("sh000300", "沪深300（大盘）"),
    ("sh000852", "中证1000（小盘）"),
)


def index_daily(symbol: str) -> pd.DataFrame:
    """Fetch daily OHLC for a Sina index symbol (e.g. sh000001)."""
    import akshare as ak

    hist = ak.stock_zh_index_daily(symbol=symbol)
    if hist is None or hist.empty:
        return pd.DataFrame()
    out = hist.copy()
    out["date"] = pd.to_datetime(out["date"])
    for col in ("open", "high", "low", "close", "volume"):
        if col in out.columns:
            out[col] = pd.to_numeric(out[col], errors="coerce")
    return out.sort_values("date").reset_index(drop=True)


def _shanghai_daily() -> pd.DataFrame:
    return index_daily("sh000001")


def shanghai_index_spot() -> dict[str, Any]:
    """Latest 上证指数 snapshot: {name, close, change, pct, date?}."""
    try:
        hist = _shanghai_daily()
        if len(hist) >= 2:
            last, prev = hist.iloc[-1], hist.iloc[-2]
            close = float(last["close"])
            prev_c = float(prev["close"])
            chg = close - prev_c
            pct = (chg / prev_c) * 100.0 if prev_c else None
            return {
                "name": "上证指数",
                "code": "sh000001",
                "close": close,
                "change": chg,
                "pct": float(pct) if pct is not None else None,
                "date": str(last["date"])[:10],
            }
    except Exception as e:  # noqa: BLE001
        log.warning("shanghai daily spot failed: %s", e)

    try:
        import akshare as ak

        df = ak.stock_zh_index_spot_sina()
    except Exception as e:  # noqa: BLE001
        log.warning("stock_zh_index_spot_sina failed: %s", e)
        return {}
    if df is None or df.empty:
        return {}
    name_col = "名称" if "名称" in df.columns else df.columns[1]
    code_col = "代码" if "代码" in df.columns else df.columns[0]
    row = df[df[name_col].astype(str) == "上证指数"]
    if row.empty:
        row = df[df[code_col].astype(str).str.contains("sh000001|000001", case=False, na=False)]
    if row.empty:
        return {}
    r = row.iloc[0]
    pct = pd.to_numeric(r.get("涨跌幅"), errors="coerce")
    chg = pd.to_numeric(r.get("涨跌额"), errors="coerce")
    close = pd.to_numeric(r.get("最新价"), errors="coerce")
    return {
        "name": "上证指数",
        "code": str(r.get(code_col, "sh000001")),
        "close": float(close) if pd.notna(close) else None,
        "change": float(chg) if pd.notna(chg) else None,
        "pct": float(pct) if pd.notna(pct) else None,
    }


def market_breadth() -> dict[str, Any]:
    """沪深涨跌家数 from legu activity: {up, down, flat, limit_up, limit_down, asof}."""
    import akshare as ak

    try:
        df = ak.stock_market_activity_legu()
    except Exception as e:  # noqa: BLE001
        log.warning("stock_market_activity_legu failed: %s", e)
        return {}
    if df is None or df.empty or "item" not in df.columns:
        return {}
    m = {str(k).strip(): v for k, v in zip(df["item"], df["value"])}

    def num(key: str) -> int | None:
        v = m.get(key)
        if v is None:
            return None
        try:
            return int(float(v))
        except (TypeError, ValueError):
            return None

    asof = m.get("统计日期")
    return {
        "up": num("上涨"),
        "down": num("下跌"),
        "flat": num("平盘"),
        "limit_up": num("涨停"),
        "limit_down": num("跌停"),
        "asof": str(asof) if asof is not None else None,
    }


def shanghai_window_return(end: pd.Timestamp | str | None, window: int) -> dict[str, Any]:
    """上证近 window 个交易日（截至 end）收盘相对涨跌幅。"""
    try:
        hist = _shanghai_daily()
    except Exception as e:  # noqa: BLE001
        log.warning("shanghai_window_return failed: %s", e)
        return {}
    if hist.empty:
        return {}
    end_ts = pd.Timestamp(end) if end is not None else hist["date"].iloc[-1]
    hist = hist[hist["date"] <= end_ts]
    if hist.empty:
        return {}
    # N 日涨幅 = 今日收盘 / N 个交易日前收盘 − 1，因此取 window+1 根收盘。
    n = max(int(window), 1)
    tail = hist.tail(n + 1)
    if len(tail) < 2:
        close = float(tail.iloc[-1]["close"])
        return {
            "pct": 0.0,
            "close": close,
            "start": str(tail.iloc[0]["date"])[:10],
            "end": str(tail.iloc[-1]["date"])[:10],
            "days": max(len(tail) - 1, 0),
        }
    start_c = float(tail.iloc[0]["close"])
    end_c = float(tail.iloc[-1]["close"])
    pct = (end_c / start_c - 1.0) * 100.0 if start_c else None
    return {
        "pct": float(pct) if pct is not None else None,
        "close": end_c,
        "start": str(tail.iloc[0]["date"])[:10],
        "end": str(tail.iloc[-1]["date"])[:10],
        "days": int(len(tail) - 1),
    }


def market_snapshot(end: pd.Timestamp | str | None = None, window: int = 5) -> dict[str, Any]:
    """Combined strip: spot + breadth + optional window return."""
    return {
        "index": shanghai_index_spot(),
        "breadth": market_breadth(),
        "window": shanghai_window_return(end, window),
    }
