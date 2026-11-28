"""Raw data providers. Every function returns DataFrames in the app's canonical schema.

Sector list: columns [code, name, parent]
Daily bars:  columns BAR_COLUMNS = [code, name, date, open, high, low, close, volume, amount]

AKShare endpoint names/columns drift between versions, so each adapter checks columns at runtime.
"""
from __future__ import annotations

import json
import logging
import random
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeout
from pathlib import Path
from typing import Callable, TypeVar

import pandas as pd

from .config import BAR_COLUMNS, MAX_RETRIES, REQUEST_SLEEP, REQUEST_TIMEOUT, TUSHARE_TOKEN

log = logging.getLogger(__name__)
T = TypeVar("T")


class RateLimited(RuntimeError):
    pass


_timeout_pool = ThreadPoolExecutor(max_workers=8, thread_name_prefix="req")


def _call_with_timeout(fn: Callable[[], T], seconds: float) -> T:
    # Some AKShare calls pass no timeout to requests, and the SW server sometimes stalls mid-TLS-handshake.
    fut = _timeout_pool.submit(fn)
    try:
        return fut.result(timeout=seconds)
    except FutureTimeout:
        raise TimeoutError(f"no response in {seconds:.0f}s") from None


def with_retry(fn: Callable[[], T], what: str, retries: int = MAX_RETRIES) -> T:
    delay = 2.0
    last: Exception | None = None
    for attempt in range(1, retries + 1):
        try:
            out = _call_with_timeout(fn, REQUEST_TIMEOUT)
            time.sleep(REQUEST_SLEEP + random.uniform(0, REQUEST_SLEEP))
            return out
        except Exception as e:  # noqa: BLE001 - upstream raises anything from KeyError to SSL errors
            last = e
            msg = repr(e)
            # Eastmoney push2 bans escalate if hammered; stop instead of retrying.
            if "RateLimit" in type(e).__name__ or "限流" in msg:
                raise RateLimited(f"{what}: {msg[:200]}") from e
            log.warning("%s failed (attempt %d/%d): %s", what, attempt, retries, msg[:200])
            if attempt < retries:
                time.sleep(delay + random.uniform(0, 1))
                delay *= 2
    raise RuntimeError(f"{what} failed after {retries} attempts: {last!r}"[:400])


def clean_name(name: str) -> str:
    """申万二级部分名称带罗马数字后缀（如“林业Ⅱ”），显示时去掉。"""
    return re.sub(r"[ⅡⅢⅠ]+$", "", str(name)).strip()


def _pick(df: pd.DataFrame, *cands: str) -> str:
    for c in cands:
        if c in df.columns:
            return c
    raise KeyError(f"none of {cands} in columns {list(df.columns)}")


def _finish_bars(out: pd.DataFrame) -> pd.DataFrame:
    for c in BAR_COLUMNS:
        if c not in out.columns:
            out[c] = pd.NA
    out = out[BAR_COLUMNS].copy()
    # 年文件多为 YYYYMMDD，today.js 为 YYYY-MM-DD，统一用 mixed 解析
    out["date"] = pd.to_datetime(out["date"], format="mixed").dt.normalize()
    for c in ["open", "high", "low", "close", "volume", "amount"]:
        out[c] = pd.to_numeric(out[c], errors="coerce")
    return out.dropna(subset=["close"]).sort_values("date").reset_index(drop=True)


# ---------------------------------------------------------------- Shenwan via AKShare
def sw_sector_list(level: int) -> pd.DataFrame:
    import akshare as ak

    fn = {1: "sw_index_first_info", 2: "sw_index_second_info", 3: "sw_index_third_info"}[level]
    raw = with_retry(lambda: getattr(ak, fn)(), f"ak.{fn}")
    code_col = _pick(raw, "行业代码", "指数代码", "code")
    name_col = _pick(raw, "行业名称", "指数名称", "name")
    parent = raw["上级行业"] if "上级行业" in raw.columns else ""
    out = pd.DataFrame(
        {
            "code": raw[code_col].astype(str).str.replace(r"\.SI$", "", regex=True),
            "name": raw[name_col].map(clean_name),
            "parent": parent,
        }
    )
    return out.drop_duplicates("code").reset_index(drop=True)


def sw_daily(code: str, name: str, start: pd.Timestamp | None = None) -> pd.DataFrame:
    """ak.index_hist_sw returns full history (no date filter), so we trim client-side."""
    import akshare as ak

    if hasattr(ak, "index_hist_sw"):
        raw = with_retry(lambda: ak.index_hist_sw(symbol=code, period="day"), f"index_hist_sw({code})")
    else:  # very old akshare
        raw = with_retry(lambda: ak.sw_index_daily(symbol=code), f"sw_index_daily({code})")
    out = pd.DataFrame(
        {
            "code": code,
            "name": name,
            "date": raw[_pick(raw, "日期", "date")],
            "open": raw.get("开盘", raw.get("open")),
            "high": raw.get("最高", raw.get("high")),
            "low": raw.get("最低", raw.get("low")),
            "close": raw[_pick(raw, "收盘", "close")],
            "volume": raw.get("成交量", raw.get("vol")),
            "amount": raw.get("成交额", raw.get("amount")),
        }
    )
    out = _finish_bars(out)
    if start is not None:
        out = out[out["date"] >= start]
    return out


SW_ANALYSIS_URL = "https://www.swsresearch.com/institute-sw/api/index_analysis/index_analysis_report/"
SW_LEVEL_TYPE = {1: "一级行业", 2: "二级行业", 3: "三级行业"}


def sw_analysis_by_code(level: int, code: str, name: str, start: pd.Timestamp, end: pd.Timestamp) -> pd.DataFrame:
    """Close/volume for one SW index from the 申万指数分析 API (the endpoint behind
    ak.index_analysis_daily_sw, which hard-codes swindexcode="all" and page_size=50).
    Querying one code with a big page returns a year in ~1 request. No OHLC."""
    import requests

    params = {
        "page": 1, "page_size": 1000, "index_type": SW_LEVEL_TYPE[level], "type": "DAY", "swindexcode": code,
        "start_date": start.strftime("%Y-%m-%d"), "end_date": end.strftime("%Y-%m-%d"),
    }
    headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/120.0 Safari/537.36"}
    rows: list[dict] = []
    while True:
        def get(p=dict(params)):
            r = requests.get(SW_ANALYSIS_URL, params=p, headers=headers, timeout=30, verify=False)
            r.raise_for_status()
            return r.json()["data"]

        data = with_retry(get, f"sw_analysis({code})")
        rows += data["results"]
        if len(rows) >= data["count"] or not data["results"]:
            break
        params["page"] += 1
    if not rows:
        return pd.DataFrame(columns=BAR_COLUMNS)
    raw = pd.DataFrame(rows)
    out = pd.DataFrame(
        {
            "code": code,
            "name": name,
            "date": raw["bargaindate"].astype(str).str[:10],
            "close": raw["closeindex"],
            "volume": raw.get("bargainamount"),
        }
    )
    return _finish_bars(out)


def sw_analysis_bulk(level: int, start: pd.Timestamp, end: pd.Timestamp) -> pd.DataFrame:
    """All sectors of one level for a date range via AKShare (50 rows/page, slow for long ranges)."""
    import akshare as ak

    sym = SW_LEVEL_TYPE[level]
    raw = with_retry(
        lambda: ak.index_analysis_daily_sw(symbol=sym, start_date=start.strftime("%Y%m%d"), end_date=end.strftime("%Y%m%d")),
        f"index_analysis_daily_sw({sym})",
    )
    out = pd.DataFrame(
        {
            "code": raw[_pick(raw, "指数代码")].astype(str).str.replace(r"\.SI$", "", regex=True),
            "name": raw[_pick(raw, "指数名称")].map(clean_name),
            "date": raw[_pick(raw, "发布日期")],
            "close": raw[_pick(raw, "收盘指数")],
            "volume": raw.get("成交量"),
        }
    )
    return _finish_bars(out)


# ---------------------------------------------------------------- Tonghuashun (同花顺) boards via d.10jqka.com.cn
# Industry: bk_{code} works directly (codes like 881121).
# Concept: public code (30xxxx) needs a one-time detail-page lookup for inner clid (88xxxx), then bk_{clid}.
_ths_v_lock = threading.Lock()
_ths_v_cookie: str | None = None
_ths_clid_lock = threading.Lock()


def _ths_v() -> str:
    """同花顺防爬 cookie `v=`，进程内复用。"""
    global _ths_v_cookie
    with _ths_v_lock:
        if _ths_v_cookie:
            return _ths_v_cookie
        from py_mini_racer import MiniRacer
        from akshare.datasets import get_ths_js

        ctx = MiniRacer()
        ctx.eval(Path(get_ths_js("ths.js")).read_text(encoding="utf-8"))
        _ths_v_cookie = str(ctx.call("v"))
        return _ths_v_cookie


def _ths_clid_path() -> Path:
    from .config import CACHE_DIR, ensure_dirs

    ensure_dirs()
    return CACHE_DIR / "ths_concept_clid.csv"


def _load_clid_map() -> dict[str, str]:
    p = _ths_clid_path()
    if not p.exists():
        return {}
    df = pd.read_csv(p, dtype=str)
    if "code" not in df.columns or "clid" not in df.columns:
        return {}
    return dict(zip(df["code"].astype(str), df["clid"].astype(str)))


def _save_clid_map(mapping: dict[str, str]) -> None:
    p = _ths_clid_path()
    pd.DataFrame({"code": list(mapping.keys()), "clid": list(mapping.values())}).to_csv(p, index=False)


def _resolve_concept_clid(code: str) -> str:
    """Map 同花顺概念公开代码 -> 行情接口内部 clid；结果落盘复用。"""
    code = str(code)
    with _ths_clid_lock:
        mapping = _load_clid_map()
        if code in mapping and mapping[code]:
            return mapping[code]
    import requests

    v = _ths_v()
    url = f"https://q.10jqka.com.cn/gn/detail/code/{code}"
    headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/120.0 Safari/537.36", "Cookie": f"v={v}"}

    def get():
        r = requests.get(url, headers=headers, timeout=REQUEST_TIMEOUT)
        r.raise_for_status()
        m = re.search(r'id=["\']clid["\'][^>]*value=["\'](\d+)["\']', r.text)
        if not m:
            raise RuntimeError(f"clid not found for concept {code}")
        return m.group(1)

    clid = with_retry(get, f"ths_clid({code})")
    with _ths_clid_lock:
        mapping = _load_clid_map()
        mapping[code] = clid
        _save_clid_map(mapping)
    return clid


def _ths_line_code(kind: str, code: str) -> str:
    if kind == "industry":
        return str(code)
    if kind == "concept":
        return _resolve_concept_clid(code)
    raise ValueError(f"unknown ths kind: {kind}")


def _ths_fetch_year(line_code: str, year: int) -> pd.DataFrame:
    import requests

    v = _ths_v()
    url = f"https://d.10jqka.com.cn/v4/line/bk_{line_code}/01/{year}.js"
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/120.0 Safari/537.36",
        "Referer": "http://q.10jqka.com.cn",
        "Host": "d.10jqka.com.cn",
        "Cookie": f"v={v}",
    }

    def get():
        r = requests.get(url, headers=headers, timeout=REQUEST_TIMEOUT)
        # Newer boards often have no file for early years — treat as empty, don't retry.
        if r.status_code == 404:
            return pd.DataFrame()
        # Transient gateway blips are common; retry a couple times, then skip the year.
        if r.status_code >= 500:
            raise RuntimeError(f"HTTP {r.status_code}")
        r.raise_for_status()
        text = r.text
        start = text.find("{")
        if start < 0:
            return pd.DataFrame()
        payload = text[start:]
        if payload.endswith(")"):
            payload = payload[:-1]
        if payload.endswith(";"):
            payload = payload[:-1]
        data = json.loads(payload).get("data") or ""
        if not data:
            return pd.DataFrame()
        rows = [x.split(",") for x in data.split(";") if x.strip()]
        if not rows:
            return pd.DataFrame()
        df = pd.DataFrame(rows)
        # date, open, high, low, close, volume, amount, ...
        df = df.iloc[:, :7]
        df.columns = ["date", "open", "high", "low", "close", "volume", "amount"]
        return df

    # Fewer retries than the global default — year files are optional history.
    return with_retry(get, f"ths_line({line_code},{year})", retries=2)


def _ths_fetch_today(line_code: str) -> pd.DataFrame:
    """盘中/收盘当日 K：年文件往往不含今天，需单独拉 today.js。"""
    import requests

    v = _ths_v()
    url = f"https://d.10jqka.com.cn/v4/line/bk_{line_code}/01/today.js"
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/120.0 Safari/537.36",
        "Referer": "http://q.10jqka.com.cn",
        "Host": "d.10jqka.com.cn",
        "Cookie": f"v={v}",
    }

    def get():
        r = requests.get(url, headers=headers, timeout=REQUEST_TIMEOUT)
        if r.status_code == 404:
            return pd.DataFrame()
        if r.status_code >= 500:
            raise RuntimeError(f"HTTP {r.status_code}")
        r.raise_for_status()
        text = r.text
        start = text.find("{")
        if start < 0:
            return pd.DataFrame()
        payload = text[start:]
        if payload.endswith(")"):
            payload = payload[:-1]
        if payload.endswith(";"):
            payload = payload[:-1]
        root = json.loads(payload)
        # {"bk_881121": {"1":"20261123","7":open,"8":high,"9":low,"11":close,"13":vol,"19":amt,...}}
        block = None
        if isinstance(root, dict):
            for _k, val in root.items():
                if isinstance(val, dict) and "1" in val:
                    block = val
                    break
        if not block:
            return pd.DataFrame()
        d = str(block.get("1") or "")
        if len(d) != 8 or not d.isdigit():
            return pd.DataFrame()
        return pd.DataFrame(
            [{
                "date": f"{d[:4]}-{d[4:6]}-{d[6:8]}",
                "open": block.get("7"),
                "high": block.get("8"),
                "low": block.get("9"),
                "close": block.get("11"),
                "volume": block.get("13"),
                "amount": block.get("19"),
            }]
        )

    return with_retry(get, f"ths_today({line_code})", retries=2)


def ths_sector_list(kind: str) -> pd.DataFrame:
    """kind: 'industry' | 'concept'."""
    import akshare as ak

    if kind == "industry":
        raw = with_retry(ak.stock_board_industry_name_ths, "stock_board_industry_name_ths")
    elif kind == "concept":
        raw = with_retry(ak.stock_board_concept_name_ths, "stock_board_concept_name_ths")
    else:
        raise ValueError(kind)
    return pd.DataFrame(
        {
            "code": raw[_pick(raw, "code")].astype(str),
            "name": raw[_pick(raw, "name")].astype(str),
            "parent": "",
        }
    ).drop_duplicates("code").reset_index(drop=True)


def ths_daily(code: str, name: str, start: pd.Timestamp | None = None, kind: str = "industry") -> pd.DataFrame:
    """Download 同花顺板块指数日 K. `kind` is bound in store.update.

    年文件常不含「今天」；追加 today.js，盘中也能更新到当日。
    """
    start = pd.Timestamp(start or "2023-01-01").normalize()
    end = pd.Timestamp.today().normalize()
    line_code = _ths_line_code(kind, code)
    parts = []
    # 仅刷新「今天」时跳过年文件，加快侧栏「更新数据」
    only_today = start >= end
    if not only_today:
        for year in range(int(start.year), int(end.year) + 1):
            try:
                part = _ths_fetch_year(line_code, year)
            except Exception as e:  # noqa: BLE001 — one bad year must not kill the whole board
                log.warning("ths %s %s year %s skipped: %s", kind, name, year, e)
                part = pd.DataFrame()
            if not part.empty:
                parts.append(part)
            time.sleep(REQUEST_SLEEP * 0.35)
    try:
        today = _ths_fetch_today(line_code)
        if not today.empty:
            parts.append(today)
    except Exception as e:  # noqa: BLE001
        log.warning("ths %s %s today skipped: %s", kind, name, e)
    if not parts:
        return pd.DataFrame(columns=BAR_COLUMNS)
    raw = pd.concat(parts, ignore_index=True)
    out = pd.DataFrame(
        {
            "code": code,
            "name": name,
            "date": raw["date"],
            "open": raw["open"],
            "high": raw["high"],
            "low": raw["low"],
            "close": raw["close"],
            "volume": raw["volume"],
            "amount": raw["amount"],
        }
    )
    out = _finish_bars(out)
    # 同年文件 + today 可能重复，保留较新一行（today 在后）
    out = out.drop_duplicates(["code", "date"], keep="last")
    return out[out["date"] >= start].reset_index(drop=True)


# ---------------------------------------------------------------- Eastmoney fallback via AKShare
def em_sector_list() -> pd.DataFrame:
    import akshare as ak

    raw = with_retry(ak.stock_board_industry_name_em, "stock_board_industry_name_em", retries=2)
    return pd.DataFrame(
        {
            "code": raw[_pick(raw, "板块代码")].astype(str),
            "name": raw[_pick(raw, "板块名称")].astype(str),
            "parent": "",
        }
    )


def em_daily(code: str, name: str, start: pd.Timestamp | None = None) -> pd.DataFrame:
    import akshare as ak

    s = (start or pd.Timestamp("2023-01-01")).strftime("%Y%m%d")
    e = pd.Timestamp.today().strftime("%Y%m%d")
    raw = with_retry(
        lambda: ak.stock_board_industry_hist_em(symbol=name, start_date=s, end_date=e, period="日k", adjust=""),
        f"stock_board_industry_hist_em({name})",
        retries=2,
    )
    out = pd.DataFrame(
        {
            "code": code,
            "name": name,
            "date": raw[_pick(raw, "日期")],
            "open": raw.get("开盘"),
            "high": raw.get("最高"),
            "low": raw.get("最低"),
            "close": raw[_pick(raw, "收盘")],
            "volume": raw.get("成交量"),
            "amount": raw.get("成交额"),
        }
    )
    return _finish_bars(out)


# ---------------------------------------------------------------- Tushare (optional)
def tushare_available() -> bool:
    if not TUSHARE_TOKEN:
        return False
    try:
        import tushare  # noqa: F401
    except ImportError:
        return False
    return True


def _ts_pro():
    import tushare as ts

    return ts.pro_api(TUSHARE_TOKEN)


def tushare_sw_sector_list(level: int) -> pd.DataFrame:
    pro = _ts_pro()
    raw = with_retry(lambda: pro.index_classify(level=f"L{level}", src="SW2021"), "tushare.index_classify")
    return pd.DataFrame(
        {
            "code": raw["index_code"].str.replace(r"\.SI$", "", regex=True),
            "name": raw["industry_name"].map(clean_name),
            "parent": raw.get("parent_code", ""),
        }
    )


def tushare_sw_daily(code: str, name: str, start: pd.Timestamp | None = None) -> pd.DataFrame:
    pro = _ts_pro()
    s = (start or pd.Timestamp("2023-01-01")).strftime("%Y%m%d")
    raw = with_retry(lambda: pro.sw_daily(ts_code=f"{code}.SI", start_date=s), f"tushare.sw_daily({code})")
    out = pd.DataFrame(
        {
            "code": code,
            "name": name,
            "date": pd.to_datetime(raw["trade_date"], format="%Y%m%d"),
            "open": raw["open"],
            "high": raw["high"],
            "low": raw["low"],
            "close": raw["close"],
            "volume": raw.get("vol"),
            "amount": raw.get("amount"),
        }
    )
    return _finish_bars(out)
