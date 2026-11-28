"""同花顺一级行业成分股：成员列表 + 近 N 日 K 线 + 展示行情表。

成分与当日估值字段来自同花顺行业详情页；5/10 日涨跌幅由腾讯前复权日 K 计算。
"""
from __future__ import annotations

import logging
import random
import re
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Callable

import numpy as np
import pandas as pd
import requests
from bs4 import BeautifulSoup
from py_mini_racer import MiniRacer

from .config import CACHE_DIR, REQUEST_SLEEP, REQUEST_TIMEOUT, ensure_dirs
from .trade_calendar import latest_complete_trading_day

log = logging.getLogger(__name__)
Progress = Callable[[int, int, str], None]

STOCK_BAR_DAYS = 120  # ≈5～6 个月交易日，覆盖 100 日均排名
MEMBER_COLUMNS = ["sector_code", "sector_name", "stock_code", "stock_name"]
QUOTE_COLUMNS = [
    "stock_code", "stock_name", "date", "price", "pct", "volume", "amount",
    "pe_ttm", "turnover_pct", "vol_ratio",
]
STOCK_BAR_COLUMNS = ["code", "name", "date", "open", "high", "low", "close", "volume", "amount"]

_ths_js_text: str | None = None
_ths_v_lock = __import__("threading").Lock()


def members_path(dataset: str) -> Path:
    return CACHE_DIR / f"{dataset}_members.csv"


def stock_bars_path() -> Path:
    return CACHE_DIR / "stock_bars.parquet"


def stock_quotes_path() -> Path:
    return CACHE_DIR / "stock_quotes.parquet"


def _session() -> requests.Session:
    s = requests.Session()
    s.trust_env = False
    s.headers.update({
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
            "(KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36"
        ),
    })
    return s


def _ths_js() -> str:
    global _ths_js_text
    if _ths_js_text is None:
        from akshare.datasets import get_ths_js
        _ths_js_text = Path(get_ths_js("ths.js")).read_text(encoding="utf-8")
    return _ths_js_text


def _ths_v() -> str:
    with _ths_v_lock:
        ctx = MiniRacer()
        ctx.eval(_ths_js())
        return str(ctx.call("v"))


def _parse_yi_num(text: str) -> float:
    """解析同花顺 '1.21亿' / '3.5万' / 纯数字。"""
    s = str(text).strip().replace(",", "")
    if not s or s in ("--", "-", "—"):
        return float("nan")
    m = re.match(r"^([+-]?\d+(?:\.\d+)?)(亿|万)?$", s)
    if not m:
        try:
            return float(s)
        except ValueError:
            return float("nan")
    val = float(m.group(1))
    unit = m.group(2)
    if unit == "亿":
        return val * 1e8
    if unit == "万":
        return val * 1e4
    return val


def _ths_board_path(kind: str) -> str:
    """同花顺板块详情路径：行业 thshy / 概念 gn。"""
    return "gn" if str(kind) == "concept" else "thshy"


def _ths_headers(sector_code: str, v: str, kind: str = "industry") -> dict[str, str]:
    path = _ths_board_path(kind)
    return {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
            "(KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36"
        ),
        "Cookie": f"v={v}",
        "hexin-v": v,
        "Referer": f"https://q.10jqka.com.cn/{path}/detail/code/{sector_code}/",
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    }


def _parse_ths_member_table(soup: BeautifulSoup) -> list[dict]:
    table = soup.find("table", class_="m-table")
    if not table:
        return []
    rows: list[dict] = []
    for tr in table.find_all("tr")[1:]:
        tds = [td.get_text(strip=True) for td in tr.find_all("td")]
        if len(tds) < 9:
            continue
        code = re.sub(r"\D", "", tds[1])
        if len(code) != 6:
            continue
        rows.append({
            "stock_code": code,
            "stock_name": _norm_stock_name(tds[2]),
            "price": pd.to_numeric(tds[3], errors="coerce"),
            "pct": pd.to_numeric(tds[4], errors="coerce"),
            "turnover_pct": pd.to_numeric(tds[7], errors="coerce"),
            "vol_ratio": pd.to_numeric(tds[8], errors="coerce"),
            "amount": _parse_yi_num(tds[10]) if len(tds) > 10 else float("nan"),
            "pe_ttm": pd.to_numeric(tds[13], errors="coerce") if len(tds) > 13 else float("nan"),
            "volume": float("nan"),  # 详情页无成交量列，后续用腾讯/K线补
        })
    return rows


def fetch_ths_members(sector_code: str, kind: str = "industry") -> pd.DataFrame:
    """抓取同花顺行业/概念成分股（涨跌幅排序 desc+asc 各最多约 100，合并去重）。"""
    sector_code = str(sector_code)
    kind = "concept" if str(kind) == "concept" else "industry"
    path = _ths_board_path(kind)
    s = _session()
    by_code: dict[str, dict] = {}
    for order in ("desc", "asc"):
        page = 1
        empty_streak = 0
        while page <= 15:
            v = _ths_v()
            url = (
                f"https://q.10jqka.com.cn/{path}/detail/code/{sector_code}/"
                f"field/199112/order/{order}/page/{page}/"
            )
            try:
                r = s.get(
                    url,
                    headers=_ths_headers(sector_code, v, kind=kind),
                    timeout=REQUEST_TIMEOUT,
                )
                r.encoding = "gbk"
            except Exception as e:  # noqa: BLE001
                log.warning("ths members %s/%s %s p%s: %s", kind, sector_code, order, page, e)
                empty_streak += 1
                if empty_streak >= 2:
                    break
                time.sleep(1.0)
                continue
            soup = BeautifulSoup(r.text, "lxml")
            part = _parse_ths_member_table(soup)
            if not part:
                # 偶发空页：换 cookie 重试一次
                time.sleep(0.6)
                v = _ths_v()
                r = s.get(
                    url,
                    headers=_ths_headers(sector_code, v, kind=kind),
                    timeout=REQUEST_TIMEOUT,
                )
                r.encoding = "gbk"
                soup = BeautifulSoup(r.text, "lxml")
                part = _parse_ths_member_table(soup)
            if not part:
                empty_streak += 1
                if empty_streak >= 2 or page >= 6:
                    break
                page += 1
                continue
            empty_streak = 0
            for row in part:
                by_code[row["stock_code"]] = row
            # 同花顺单排序方向通常最多 5 页（100 只）
            if page >= 5 and len(part) < 20:
                break
            page += 1
            time.sleep(REQUEST_SLEEP * 0.6 + random.uniform(0, 0.25))
    if not by_code:
        return pd.DataFrame()
    return pd.DataFrame(list(by_code.values())).reset_index(drop=True)


def fetch_ths_industry_members(sector_code: str) -> pd.DataFrame:
    """兼容旧调用：行业成分。"""
    return fetch_ths_members(sector_code, kind="industry")


def _norm_stock_name(s: object) -> str:
    """统一股票简称：去掉所有空白（腾讯偶发「诺 普 信」导致与成分表对不上）。"""
    if s is None:
        return ""
    try:
        if isinstance(s, float) and pd.isna(s):
            return ""
    except (TypeError, ValueError):
        pass
    return "".join(str(s).split())


def _tencent_prefix(code: str) -> str:
    """腾讯行情/K线市场前缀。北交所含 4/8 开头及 92 开头新代码。"""
    c = str(code).zfill(6)
    # 北交所：4xxxxx / 8xxxxx / 92xxxx（勿把 92 当成沪市 9 开头）
    if c.startswith(("4", "8")) or c.startswith("92"):
        return f"bj{c}"
    if c.startswith(("5", "6", "9")):
        return f"sh{c}"
    return f"sz{c}"


def tencent_quotes(codes: list[str]) -> dict[str, dict]:
    """批量腾讯行情：补成交量/换手/市盈/量比等。"""
    result: dict[str, dict] = {}
    if not codes:
        return result
    uniq = list(dict.fromkeys(str(c).zfill(6) for c in codes))
    for i in range(0, len(uniq), 60):
        batch = uniq[i : i + 60]
        url = "https://qt.gtimg.cn/q=" + ",".join(_tencent_prefix(c) for c in batch)
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        try:
            with urllib.request.urlopen(req, timeout=12) as resp:
                data = resp.read().decode("gbk", errors="ignore")
        except Exception as e:  # noqa: BLE001
            log.warning("tencent_quote batch failed: %s", e)
            continue
        for line in data.strip().split(";"):
            if not line.strip() or "=" not in line or '"' not in line:
                continue
            key = line.split("=")[0].split("_")[-1]
            vals = line.split('"')[1].split("~")
            if len(vals) < 50:
                continue
            code = key[2:]

            def _f(idx: int) -> float:
                try:
                    return float(vals[idx]) if vals[idx] not in ("", None) else float("nan")
                except ValueError:
                    return float("nan")

            result[code] = {
                "stock_name": _norm_stock_name(vals[1]),
                "price": _f(3),
                "pct": _f(32),
                "volume": _f(36) * 100.0,
                "amount": _f(37) * 10000.0,
                "turnover_pct": _f(38),
                "pe_ttm": _f(39),
                "vol_ratio": _f(49),
            }
        time.sleep(0.05)
    return result


def _em_secid(code: str) -> str:
    """东财 secid：沪 1. / 深与北交所 0.（92/4/8 开头走北交所）。"""
    c = str(code).zfill(6)
    if c.startswith(("4", "8")) or c.startswith("92"):
        return f"0.{c}"
    if c.startswith(("5", "6", "9")):
        return f"1.{c}"
    return f"0.{c}"


def _rows_to_bars(code: str, name: str, rows: list) -> pd.DataFrame:
    """Normalize variable-width OHLC rows → STOCK_BAR_COLUMNS."""
    if not rows:
        return pd.DataFrame(columns=STOCK_BAR_COLUMNS)
    norm = []
    for row in rows:
        if isinstance(row, str):
            parts = row.split(",")
        else:
            parts = list(row)
        if len(parts) < 5:
            continue
        # common: date, open, close, high, low, volume[, ...]
        # some feeds: date, open, close, high, low, volume, extra...
        date, o, c, h, l = parts[0], parts[1], parts[2], parts[3], parts[4]
        vol = parts[5] if len(parts) > 5 else None
        norm.append((date, o, h, l, c, vol))
    if not norm:
        return pd.DataFrame(columns=STOCK_BAR_COLUMNS)
    df = pd.DataFrame(norm, columns=["date", "open", "high", "low", "close", "volume"])
    out = pd.DataFrame({
        "code": str(code).zfill(6),
        "name": name or "",
        "date": pd.to_datetime(df["date"]),
        "open": pd.to_numeric(df["open"], errors="coerce"),
        "high": pd.to_numeric(df["high"], errors="coerce"),
        "low": pd.to_numeric(df["low"], errors="coerce"),
        "close": pd.to_numeric(df["close"], errors="coerce"),
        "volume": pd.to_numeric(df["volume"], errors="coerce"),
        "amount": pd.NA,
    })
    return out.dropna(subset=["close"]).sort_values("date").reset_index(drop=True)


def tencent_daily(code: str, days: int = STOCK_BAR_DAYS, name: str = "") -> pd.DataFrame:
    """个股近 N 日 K：腾讯 newfqkline 优先，失败再试东财 push2his。"""
    s = _session()
    pref = _tencent_prefix(code)
    # 1) 腾讯新接口（旧 fqkline 对科创板常 501）
    try:
        url = (
            "https://web.ifzq.gtimg.cn/appstock/app/newfqkline/get"
            f"?param={pref},day,,,{int(days)},qfq"
        )
        r = s.get(url, timeout=15)
        if r.status_code == 200:
            block = (r.json().get("data") or {}).get(pref) or {}
            rows = block.get("qfqday") or block.get("day") or []
            out = _rows_to_bars(code, name, rows)
            if not out.empty:
                return out
    except Exception as e:  # noqa: BLE001
        log.debug("tencent newfqkline %s: %s", code, e)

    # 2) 东财日 K
    try:
        url = "https://push2his.eastmoney.com/api/qt/stock/kline/get"
        r = s.get(
            url,
            params={
                "secid": _em_secid(code),
                "fields1": "f1,f2,f3,f4,f5,f6",
                "fields2": "f51,f52,f53,f54,f55,f56,f57,f58",
                "klt": "101",
                "fqt": "1",
                "end": "20500101",
                "lmt": str(int(days)),
            },
            timeout=15,
        )
        if r.status_code == 200:
            klines = ((r.json().get("data") or {}).get("klines")) or []
            # date,open,close,high,low,volume,amount,...
            rows = []
            for line in klines:
                p = str(line).split(",")
                if len(p) >= 6:
                    rows.append([p[0], p[1], p[2], p[3], p[4], p[5]])
            out = _rows_to_bars(code, name, rows)
            if not out.empty:
                return out
    except Exception as e:  # noqa: BLE001
        log.debug("em kline %s: %s", code, e)

    return pd.DataFrame(columns=STOCK_BAR_COLUMNS)


def load_members(dataset: str) -> pd.DataFrame:
    p = members_path(dataset)
    if not p.exists():
        return pd.DataFrame(columns=MEMBER_COLUMNS)
    df = pd.read_csv(p, dtype={"sector_code": str, "stock_code": str}).fillna("")
    if "stock_name" in df.columns:
        df["stock_name"] = df["stock_name"].map(_norm_stock_name)
    if "stock_code" in df.columns:
        df["stock_code"] = df["stock_code"].astype(str).str.zfill(6)
    return df


_bars_mem: tuple[float, pd.DataFrame] | None = None
_quotes_mem: tuple[float, pd.DataFrame] | None = None


def load_stock_bars() -> pd.DataFrame:
    """读个股K缓存；同 mtime 命中进程内内存，避免反复解压 parquet。"""
    global _bars_mem
    p = stock_bars_path()
    if not p.exists():
        return pd.DataFrame(columns=STOCK_BAR_COLUMNS)
    mtime = p.stat().st_mtime
    if _bars_mem is not None and _bars_mem[0] == mtime:
        return _bars_mem[1]
    df = pd.read_parquet(p)
    df["date"] = pd.to_datetime(df["date"])
    df["code"] = df["code"].astype(str).str.zfill(6)
    _bars_mem = (mtime, df)
    return df


def load_stock_quotes() -> pd.DataFrame:
    global _quotes_mem
    p = stock_quotes_path()
    if not p.exists():
        return pd.DataFrame(columns=QUOTE_COLUMNS)
    mtime = p.stat().st_mtime
    if _quotes_mem is not None and _quotes_mem[0] == mtime:
        return _quotes_mem[1]
    df = pd.read_csv(p, dtype={"stock_code": str})
    df["stock_code"] = df["stock_code"].astype(str).str.zfill(6)
    if "stock_name" in df.columns:
        df["stock_name"] = df["stock_name"].map(_norm_stock_name)
    if "date" in df.columns:
        df["date"] = pd.to_datetime(df["date"], errors="coerce")
    _quotes_mem = (mtime, df)
    return df


def _quotes_fresh_for(target: pd.Timestamp) -> bool:
    """本地报价是否已覆盖到目标交易日（是则跳过腾讯实时补丁）。"""
    q = load_stock_quotes()
    if q.empty or "date" not in q.columns:
        return False
    last = pd.to_datetime(q["date"], errors="coerce").max()
    if pd.isna(last):
        return False
    return pd.Timestamp(last).normalize() >= pd.Timestamp(target).normalize()


def update_members_and_stocks(
    dataset: str,
    sectors: pd.DataFrame,
    progress: Progress | None = None,
    bar_days: int = STOCK_BAR_DAYS,
) -> dict:
    """刷新同花顺成分股名单 + 报价；个股 K 只做增量补缺。

    本地已有足够历史时不再重拉近 N 日全量；仅：
    - 缓存里没有的新成分 → 拉 ``bar_days`` 建底仓；
    - 已有但缺最新交易日 → 只补近若干日并合并。
    点选板块不联网；名单/K 只在侧栏「更新数据」时刷新。
    """
    global _quotes_mem, _bars_mem
    ensure_dirs()
    target = latest_complete_trading_day(require_close=False)
    summary = {
        "sectors": 0, "mapped": 0, "members": 0, "bars": 0,
        "failed_sectors": [], "failed_stocks": [],
    }
    member_rows: list[dict] = []
    quote_rows: list[dict] = []
    n = len(sectors)
    rows = list(sectors.itertuples(index=False))
    done = 0
    lock = __import__("threading").Lock()
    try:
        from .config import DATASETS as _DS
        ths_kind = str(getattr(_DS.get(dataset), "ths_kind", None) or "industry")
    except Exception:  # noqa: BLE001
        ths_kind = "industry"

    def _fetch_one(row) -> tuple[str, pd.DataFrame | None, str | None]:
        sector_code = str(row.code)
        sector_name = str(row.name)
        try:
            cons = fetch_ths_members(sector_code, kind=ths_kind)
        except Exception as e:  # noqa: BLE001
            log.warning("ths members %s failed: %s", sector_name, e)
            time.sleep(0.6)
            return sector_name, None, str(e)
        if cons.empty:
            return sector_name, None, "empty"
        time.sleep(REQUEST_SLEEP * 0.25)
        return sector_name, cons, None

    # 并行拉成分（同花顺限流，不宜过高）
    with ThreadPoolExecutor(max_workers=4) as pool:
        futs = {pool.submit(_fetch_one, row): row for row in rows}
        for fut in as_completed(futs):
            row = futs[fut]
            sector_code = str(row.code)
            sector_name, cons, err = fut.result()
            with lock:
                done += 1
                if progress:
                    progress(done, n, f"同花顺成分 {sector_name}")
                if err is not None or cons is None or cons.empty:
                    summary["failed_sectors"].append(sector_name)
                    continue
                summary["mapped"] += 1
                for r in cons.itertuples(index=False):
                    member_rows.append({
                        "sector_code": sector_code,
                        "sector_name": sector_name,
                        "stock_code": str(r.stock_code).zfill(6),
                        "stock_name": str(r.stock_name),
                    })
                    quote_rows.append({
                        "stock_code": str(r.stock_code).zfill(6),
                        "stock_name": str(r.stock_name),
                        "date": target,
                        "price": r.price,
                        "pct": r.pct,
                        "volume": getattr(r, "volume", float("nan")),
                        "amount": r.amount,
                        "pe_ttm": r.pe_ttm,
                        "turnover_pct": r.turnover_pct,
                        "vol_ratio": r.vol_ratio,
                    })

    summary["sectors"] = n
    members = pd.DataFrame(member_rows)
    if not members.empty:
        members = members.drop_duplicates(["sector_code", "stock_code"]).reset_index(drop=True)
        members.to_csv(members_path(dataset), index=False)
        summary["members"] = int(len(members))
    quotes = pd.DataFrame(quote_rows)
    if not quotes.empty:
        # 同一只股票可能属多个板块：保留最新一行
        quotes = quotes.drop_duplicates("stock_code", keep="last")
        # 用腾讯批量补成交量（同花顺表无此列）
        try:
            live = tencent_quotes(quotes["stock_code"].tolist())
            for idx, code in quotes["stock_code"].items():
                q = live.get(str(code))
                if not q:
                    continue
                if pd.isna(quotes.at[idx, "volume"]) and pd.notna(q.get("volume")):
                    quotes.at[idx, "volume"] = q["volume"]
        except Exception as e:  # noqa: BLE001
            log.warning("fill volume via tencent failed: %s", e)
        quotes.to_csv(stock_quotes_path(), index=False)
        _quotes_mem = None

    codes = sorted(members["stock_code"].unique()) if not members.empty else []
    name_map = (
        members.drop_duplicates("stock_code").set_index("stock_code")["stock_name"].to_dict()
        if not members.empty else {}
    )
    if not codes:
        return summary

    # 个股 K：本地已有历史则只增量补最新日，不重拉近 5 个月
    cached = load_stock_bars()
    incr_days = 15  # 已有缓存时只补近两周，够覆盖缺日
    full_need: list[str] = []
    incr_need: list[str] = []
    if cached.empty:
        full_need = codes
    else:
        last = cached.groupby("code")["date"].max()
        have = set(cached["code"].astype(str).str.zfill(6))
        for c in codes:
            if c not in have:
                full_need.append(c)
                continue
            last_d = last.get(c)
            if last_d is None or pd.Timestamp(last_d) < pd.Timestamp(target):
                incr_need.append(c)

    parts: list[pd.DataFrame] = []
    failed_stocks: list[str] = []
    jobs: list[tuple[str, int]] = (
        [(c, bar_days) for c in full_need] + [(c, incr_days) for c in incr_need]
    )
    total_need = len(jobs)

    def _job(code: str, days: int) -> pd.DataFrame | None:
        try:
            return tencent_daily(code, days=days, name=name_map.get(code, ""))
        except Exception as e:  # noqa: BLE001
            log.warning("stock bar %s: %s", code, e)
            return None

    if total_need:
        with ThreadPoolExecutor(max_workers=6) as pool:
            futs = {pool.submit(_job, c, d): c for c, d in jobs}
            for j, fut in enumerate(as_completed(futs), 1):
                code = futs[fut]
                if progress and (j == 1 or j % 40 == 0 or j == total_need):
                    progress(j, total_need, f"补个股K {code}")
                got = fut.result()
                if got is None or got.empty:
                    failed_stocks.append(code)
                else:
                    parts.append(got)

    if parts:
        new_bars = pd.concat(parts, ignore_index=True)
        merged = pd.concat([cached, new_bars], ignore_index=True) if not cached.empty else new_bars
        merged = merged.drop_duplicates(["code", "date"], keep="last")
        cutoff = pd.Timestamp(target) - pd.Timedelta(days=max(int(bar_days * 1.7), 150))
        merged = merged[merged["date"] >= cutoff]
        if name_map:
            mapped = merged["code"].map(name_map)
            merged["name"] = mapped.fillna(merged.get("name", ""))
        tmp = stock_bars_path().with_suffix(".tmp")
        merged.sort_values(["code", "date"]).reset_index(drop=True).to_parquet(tmp, index=False)
        tmp.replace(stock_bars_path())
        _bars_mem = None
        summary["bars"] = int(len(new_bars))
    summary["failed_stocks"] = failed_stocks[:30]
    return summary


def _window_return(closes: pd.Series, n: int, *, prior: bool = False) -> float:
    """近 N 日累计涨跌幅。``prior=True`` 时不含最新交易日（以前一收为终点）。"""
    s = closes.dropna()
    if prior:
        s = s.iloc[:-1] if len(s) >= 2 else s.iloc[0:0]
    if len(s) < n + 1:
        if len(s) < 2:
            return float("nan")
        return float(s.iloc[-1] / s.iloc[0] - 1.0) * 100.0
    return float(s.iloc[-1] / s.iloc[-(n + 1)] - 1.0) * 100.0


def _merge_members_file(dataset: str, new_rows: pd.DataFrame) -> None:
    ensure_dirs()
    old = load_members(dataset)
    merged = pd.concat([old, new_rows], ignore_index=True) if not old.empty else new_rows
    if merged.empty:
        return
    merged = merged.drop_duplicates(["sector_code", "stock_code"], keep="last")
    # 同一板块只保留本轮抓到的成分（避免旧名单残留）
    if not new_rows.empty and "sector_code" in new_rows.columns:
        sc = str(new_rows["sector_code"].iloc[0])
        keep_other = merged[merged["sector_code"] != sc]
        keep_this = new_rows.drop_duplicates(["sector_code", "stock_code"])
        merged = pd.concat([keep_other, keep_this], ignore_index=True)
    merged.to_csv(members_path(dataset), index=False)


def _merge_quotes_file(new_quotes: pd.DataFrame) -> None:
    global _quotes_mem
    ensure_dirs()
    old = load_stock_quotes()
    merged = pd.concat([old, new_quotes], ignore_index=True) if not old.empty else new_quotes
    if merged.empty:
        return
    if "stock_name" in merged.columns:
        merged["stock_name"] = merged["stock_name"].map(_norm_stock_name)
    if "stock_code" in merged.columns:
        merged["stock_code"] = merged["stock_code"].astype(str).str.zfill(6)
    merged = merged.drop_duplicates("stock_code", keep="last")
    merged.to_csv(stock_quotes_path(), index=False)
    _quotes_mem = None


def _sector_index_daily_pct(dataset: str, sector_name: str) -> pd.Series:
    """板块指数日涨跌幅：index=Timestamp，value=pct_change%。"""
    from .analytics import add_pct_change

    p = CACHE_DIR / f"{dataset}_bars.parquet"
    if not p.exists():
        return pd.Series(dtype=float)
    bars = pd.read_parquet(p)
    bars["date"] = pd.to_datetime(bars["date"])
    bars = bars[bars["name"].astype(str) == str(sector_name)]
    if bars.empty:
        return pd.Series(dtype=float)
    bars = add_pct_change(bars)
    s = bars.dropna(subset=["pct_change"]).set_index("date")["pct_change"].astype(float)
    return s.sort_index()


SECTOR_SIM_WINDOWS = (5, 10, 100)  # 与板块同涨同跌相似度窗口


def sector_stock_similarity(
    pct_long: pd.DataFrame,
    sector_daily: pd.Series,
    lookback: int = 100,
) -> pd.Series:
    """个股相对板块指数的方向相似度（%）。

    取板块近 ``lookback`` 个有涨跌的交易日：板块涨/红时个股也涨/红，
    板块跌/绿时个股也跌/绿 → 计为相似；否则不相似。
    板块平盘日跳过；个股缺日跳过。返回 index=股票名，value=相似日占比×100。
    """
    if pct_long is None or pct_long.empty or sector_daily is None or sector_daily.empty:
        return pd.Series(dtype=float)
    sec = sector_daily.dropna().astype(float).sort_index()
    if sec.empty:
        return pd.Series(dtype=float)
    lb = max(1, int(lookback))
    sec = sec.iloc[-lb :]
    df = pct_long.dropna(subset=["pct_change"]).copy()
    if df.empty or "name" not in df.columns or "date" not in df.columns:
        return pd.Series(dtype=float)
    df["date"] = pd.to_datetime(df["date"])
    df["name"] = df["name"].map(_norm_stock_name)
    df = df[df["name"].astype(bool)]
    if df.empty:
        return pd.Series(dtype=float)
    pv = df.pivot_table(
        index="name", columns="date", values="pct_change", aggfunc="last",
    )
    # 对齐到板块日期
    cols = [d for d in sec.index if d in pv.columns]
    if not cols:
        # 尝试按 normalize 对齐
        pv.columns = pd.DatetimeIndex(pv.columns).normalize()
        sec.index = pd.DatetimeIndex(sec.index).normalize()
        cols = [d for d in sec.index if d in pv.columns]
    if not cols:
        return pd.Series(dtype=float)
    sec_v = sec.reindex(cols).to_numpy(dtype=float)
    stock = pv.reindex(columns=cols).to_numpy(dtype=float)
    # 板块非零才计入；个股有值才计入
    sec_up = sec_v > 0
    sec_dn = sec_v < 0
    valid = (sec_up | sec_dn) & ~np.isnan(stock)
    stock_up = stock > 0
    stock_dn = stock < 0
    match = valid & ((sec_up & stock_up) | (sec_dn & stock_dn))
    n_valid = valid.sum(axis=1)
    n_match = match.sum(axis=1)
    # 短窗口要求宽松：至少一半有效日（最少 3 日）
    min_n = max(3, int(lb * 0.5))
    with np.errstate(invalid="ignore", divide="ignore"):
        rate = np.where(n_valid >= min_n, n_match / n_valid * 100.0, np.nan)
    return pd.Series(rate, index=pv.index, dtype=float)


def sector_stock_similarity_multi(
    pct_long: pd.DataFrame,
    sector_daily: pd.Series,
    windows: tuple[int, ...] = SECTOR_SIM_WINDOWS,
) -> pd.DataFrame:
    """一次算多窗口相似度，列名如 ``5日板块相似%``。"""
    cols = {}
    for w in windows:
        s = sector_stock_similarity(pct_long, sector_daily, lookback=int(w))
        cols[f"{int(w)}日板块相似%"] = s
    if not cols:
        return pd.DataFrame()
    return pd.DataFrame(cols)


# 日内排名序列聚合：越小越强。1/2、1/3 用分位数向量化近似「从高到低取位」。
RANK_AGG_MODES = ("平均", "中位数", "1/2分位", "1/3分位", "2/3分位")


def _score_rank_groups(sub: pd.DataFrame, mode: str, min_n: int) -> pd.Series:
    """按 name 聚合「日内排名」；全程向量化，避免 groupby.apply。"""
    if sub.empty:
        return pd.Series(dtype=float)
    g = sub.groupby("name")["日内排名"]
    cnt = g.count()
    m = str(mode or "平均")
    if m == "中位数":
        scored = g.median()
    elif m == "1/2分位":
        scored = g.quantile(0.5)
    elif m == "1/3分位":
        # 从高到低约 1/3 位置 ≈ 升序分位 2/3（更看弱日）
        scored = g.quantile(2.0 / 3.0)
    elif m == "2/3分位":
        # 从高到低约 2/3 位置 ≈ 升序分位 1/3（更看强日）
        scored = g.quantile(1.0 / 3.0)
    else:
        scored = g.mean()
    return scored.where(cnt >= int(min_n))


PRIOR_DOWN_WINDOWS = (3, 5, 10, 30, 100)
PRIOR_MEDIAN_WINDOWS = (3, 5, 10, 30, 100)
NEAR_RET_WINDOWS = (2, 3, 5, 10, 20)  # 近 N 日涨跌幅默认日数（可自由改）
PRIOR_RET_WINDOWS = (2, 3, 5, 10, 20)  # 前 N 日涨跌幅默认日数（不含最新日，可自由改）
NEAR_RET_MIN, NEAR_RET_MAX = 1, 120


def normalize_day_windows(raw, *, default: tuple[int, ...] = NEAR_RET_WINDOWS) -> tuple[int, ...]:
    """解析日数窗口：支持 list/tuple/逗号分隔字符串；范围 1～120，去重升序。"""
    if raw is None:
        return tuple(default)
    if isinstance(raw, str):
        parts = [p.strip() for p in raw.replace("，", ",").replace(" ", ",").split(",") if p.strip()]
    elif isinstance(raw, (list, tuple, set)):
        parts = list(raw)
    else:
        parts = [raw]
    out: list[int] = []
    for p in parts:
        try:
            n = int(float(str(p).strip()))
        except (TypeError, ValueError):
            continue
        if NEAR_RET_MIN <= n <= NEAR_RET_MAX and n not in out:
            out.append(n)
    return tuple(sorted(out)) if out else tuple(default)


def normalize_near_ret_windows(raw) -> tuple[int, ...]:
    return normalize_day_windows(raw, default=NEAR_RET_WINDOWS)


def normalize_prior_ret_windows(raw) -> tuple[int, ...]:
    return normalize_day_windows(raw, default=PRIOR_RET_WINDOWS)


def avg_intraday_sector_ranks(
    pct: pd.DataFrame,
    windows: tuple[int, ...] = (3, 5, 10, 20, 30, 60, 100),
    prior_windows: tuple[int, ...] = (),
    prior_median_windows: tuple[int, ...] | None = PRIOR_MEDIAN_WINDOWS,
    prior_down_windows: tuple[int, ...] = PRIOR_DOWN_WINDOWS,
    sector_daily: pd.Series | None = None,
    regime_lookback: int = 10,
    agg: str = "平均",
    down_lookbacks: tuple[int, ...] = (5, 10, 20),
    down_custom: int = 30,
) -> pd.DataFrame:
    """板块内每日涨跌幅排名（1=当日最强），再对最近 N 日做聚合。

    ``agg``: ``平均`` / ``中位数`` / ``1/2分位`` / ``1/3分位`` / ``2/3分位``。
    分位按排名「从高到低」取位置（越大越弱的日子靠前）。
    ``prior_windows``：不含最新交易日的前 N 日 →「前N日均排名」（跟随 ``agg``）。
    ``prior_median_windows``：不含最新日的前 N 日 → 列键仍为「前N日中位」，
    聚合方式跟随 ``agg``（表头显示均位/中位/分位）。
    ``prior_down_windows``：不含最新日的前 N 日里板块下跌日 →「前N日跌中位」+「前N日跌中幅」
    （聚合方式跟随 ``agg``，如选 2/3 分位则按 2/3 分位）。
    ``down_lookbacks`` / ``down_custom``：含最新日的跌日窗口 → 跌N日均排名 / 跌自定均排名。
    """
    if pct is None or pct.empty or "pct_change" not in pct.columns:
        return pd.DataFrame()
    df = pct.dropna(subset=["pct_change"]).copy()
    if df.empty:
        return pd.DataFrame()
    mode = agg if agg in RANK_AGG_MODES else "平均"
    df["date"] = pd.to_datetime(df["date"])
    df["name"] = df["name"].map(_norm_stock_name)
    df = df[df["name"].astype(bool)]
    if df.empty:
        return pd.DataFrame()
    # 每日：涨幅高者排名靠前（method=min，并列同名次）
    df["日内排名"] = df.groupby("date")["pct_change"].rank(ascending=False, method="min")
    dates = sorted(df["date"].unique())
    names = df["name"].unique()
    out = pd.DataFrame(index=pd.Index(names, name="名称"))
    # 预排序后用日期下界切窗口
    df = df.sort_values("date")
    for w in windows:
        use_dates = dates[-int(w) :] if dates else dates
        if not use_dates:
            out[f"{int(w)}日均排名"] = float("nan")
            continue
        start = pd.Timestamp(use_dates[0])
        sub = df[df["date"] >= start]
        out[f"{int(w)}日均排名"] = _score_rank_groups(
            sub, mode, max(1, int(w * 0.5)),
        ).reindex(out.index)

    # 前 N 日（明确排除最新交易日）
    prior_dates = dates[:-1] if len(dates) >= 2 else []
    for w in prior_windows:
        col = f"前{int(w)}日均排名"
        use_dates = prior_dates[-int(w) :] if prior_dates else []
        if len(use_dates) < max(1, int(w * 0.5)):
            out[col] = float("nan")
            continue
        start = pd.Timestamp(use_dates[0])
        end = pd.Timestamp(use_dates[-1])
        sub = df[(df["date"] >= start) & (df["date"] <= end)]
        out[col] = _score_rank_groups(
            sub, mode, max(1, int(w * 0.5)),
        ).reindex(out.index)

    # 前 N 日排名聚合（不含最新日；跟随 agg；列键仍用「前N日中位」以兼容表头/排序）
    med_wins = prior_median_windows if prior_median_windows is not None else PRIOR_MEDIAN_WINDOWS
    for w in (med_wins or ()):
        col = f"前{int(w)}日中位"
        use_dates = prior_dates[-int(w) :] if prior_dates else []
        if len(use_dates) < max(1, int(w * 0.5)):
            out[col] = float("nan")
            continue
        start = pd.Timestamp(use_dates[0])
        end = pd.Timestamp(use_dates[-1])
        sub = df[(df["date"] >= start) & (df["date"] <= end)]
        out[col] = _score_rank_groups(
            sub, mode, max(1, int(w * 0.5)),
        ).reindex(out.index)

    # 近 N 日：按板块涨/跌日分别聚合个股排名；另算跌日 5/10/20/自定义窗口
    if sector_daily is not None and not sector_daily.empty:
        sec = sector_daily.copy()
        sec.index = pd.to_datetime(sec.index)
        sec = sec.sort_index()

        def _agg_on(day_list: list, mode_override: str | None = None) -> pd.Series:
            if not day_list:
                return pd.Series(dtype=float)
            sub = df[df["date"].isin(day_list)]
            if sub.empty:
                return pd.Series(dtype=float)
            m = mode_override if mode_override in RANK_AGG_MODES else mode
            return _score_rank_groups(sub, m, max(1, int(len(day_list) * 0.5)))

        def _agg_pct(day_list: list, mode_override: str | None = None) -> pd.Series:
            """跌日窗口内个股日涨跌幅聚合（%）；分位口径与排名一致（从高到低取位）。"""
            if not day_list:
                return pd.Series(dtype=float)
            sub = df[df["date"].isin(day_list)]
            if sub.empty:
                return pd.Series(dtype=float)
            g = sub.groupby("name")["pct_change"]
            cnt = g.count()
            min_n = max(1, int(len(day_list) * 0.5))
            m = mode_override if mode_override in RANK_AGG_MODES else mode
            if m == "中位数":
                scored = g.median()
            elif m == "1/2分位":
                scored = g.quantile(0.5)
            elif m == "1/3分位":
                scored = g.quantile(2.0 / 3.0)  # 从高到低约 1/3
            elif m == "2/3分位":
                scored = g.quantile(1.0 / 3.0)  # 从高到低约 2/3
            else:
                scored = g.mean()
            return scored.where(cnt >= min_n)

        def _down_dates(lookback: int, *, prior: bool = False) -> list:
            base = prior_dates if prior else dates
            win = base[-int(lookback) :] if base else []
            return [d for d in win if d in sec.index and float(sec.loc[d]) < 0]

        win_dates = dates[-int(regime_lookback) :] if dates else []
        up_dates = [d for d in win_dates if d in sec.index and float(sec.loc[d]) > 0]
        dn_dates = [d for d in win_dates if d in sec.index and float(sec.loc[d]) < 0]
        out["涨日均排名"] = _agg_on(up_dates).reindex(out.index)
        out["跌日均排名"] = _agg_on(dn_dates).reindex(out.index)
        out.attrs["涨日天数"] = len(up_dates)
        out.attrs["跌日天数"] = len(dn_dates)

        # 跌日固定窗口 + 自定义（列键稳定；自定义天数写入 attrs）
        down_lbs = list(down_lookbacks) if down_lookbacks else (5, 10, 20)
        custom_lb = int(down_custom) if down_custom else 0
        for lb in down_lbs:
            d_dates = _down_dates(int(lb))
            out[f"跌{int(lb)}日均排名"] = _agg_on(d_dates).reindex(out.index)
            out.attrs[f"跌{int(lb)}日天数"] = len(d_dates)
        if custom_lb >= 3:
            d_dates = _down_dates(custom_lb)
            out["跌自定均排名"] = _agg_on(d_dates).reindex(out.index)
            out.attrs["跌自定日数"] = custom_lb
            out.attrs["跌自定天数"] = len(d_dates)

        # 前 N 日（不含最新交易日）里的板块下跌日 → 排名 + 跌幅（聚合跟随 agg）
        for w in (prior_down_windows or ()):
            d_dates = _down_dates(int(w), prior=True)
            out[f"前{int(w)}日跌中位"] = _agg_on(d_dates, mode).reindex(out.index)
            out[f"前{int(w)}日跌中幅"] = _agg_pct(d_dates, mode).reindex(out.index)
            out.attrs[f"前{int(w)}日跌天数"] = len(d_dates)
    out.attrs["排名聚合"] = mode
    return out


def _ensure_stock_bars(
    codes: list[str],
    name_map: dict[str, str],
    bar_days: int = STOCK_BAR_DAYS,
    force: bool = False,
    force_days: int = 1,
) -> int:
    """增量补个股 K：缺票拉 ``bar_days`` 建底仓；已有票缺最新日则补少量日。

    ``force=True``：已有票也强制重拉 ``force_days`` 天（默认 1），合并进本地历史。
    """
    global _bars_mem
    if not codes:
        return 0
    codes = [str(c).zfill(6) for c in codes]
    target = latest_complete_trading_day(require_close=False)
    cached = load_stock_bars()
    # 强制拉取：只拉 force_days（默认 1）并入本地；非强制缺日时补 15 天防断档
    force_days = max(1, min(int(force_days or 1), 250))
    refresh_days = force_days if force else 15
    full_need: list[str] = []
    incr_need: list[str] = []
    if cached.empty:
        full_need = list(codes)
    else:
        last = cached.groupby("code")["date"].max()
        have = set(cached["code"].astype(str).str.zfill(6))
        for c in codes:
            if c not in have:
                full_need.append(c)
            elif force:
                incr_need.append(c)
            else:
                last_d = last.get(c)
                if last_d is None or pd.Timestamp(last_d) < pd.Timestamp(target):
                    incr_need.append(c)
    jobs = [(c, bar_days) for c in full_need] + [(c, refresh_days) for c in incr_need]
    if not jobs:
        return 0
    parts: list[pd.DataFrame] = []

    def _job(code: str, days: int) -> pd.DataFrame | None:
        try:
            return tencent_daily(code, days=days, name=name_map.get(code, ""))
        except Exception as e:  # noqa: BLE001
            log.warning("stock bar %s: %s", code, e)
            return None

    with ThreadPoolExecutor(max_workers=10) as pool:
        futs = {pool.submit(_job, c, d): c for c, d in jobs}
        for fut in as_completed(futs):
            got = fut.result()
            if got is not None and not got.empty:
                parts.append(got)
    if not parts:
        return 0
    new_bars = pd.concat(parts, ignore_index=True)
    merged = pd.concat([cached, new_bars], ignore_index=True) if not cached.empty else new_bars
    merged = merged.drop_duplicates(["code", "date"], keep="last")
    cutoff = pd.Timestamp(target) - pd.Timedelta(days=max(int(bar_days * 1.7), 150))
    merged = merged[merged["date"] >= cutoff]
    if name_map:
        mapped = merged["code"].map(name_map)
        merged["name"] = mapped.fillna(merged["name"] if "name" in merged.columns else "")
    tmp = stock_bars_path().with_suffix(".tmp")
    merged.sort_values(["code", "date"]).reset_index(drop=True).to_parquet(tmp, index=False)
    tmp.replace(stock_bars_path())
    _bars_mem = None  # 失效内存缓存
    return int(len(new_bars))


def ensure_sector_members(
    dataset: str,
    sector_name: str,
    sector_code: str,
    fetch_bars: bool = True,
    force: bool = False,
    force_days: int = 1,
) -> pd.DataFrame:
    """确保某板块成分已入库；缺或 ``force`` 时从同花顺拉取并写缓存。返回该板块成员表。

    ``force_days``：强制刷新时每个已有成分重拉的 K 线天数（默认 1，本地历史保留）。
    """
    members = load_members(dataset)
    sub = members[members["sector_name"] == sector_name] if not members.empty else pd.DataFrame()
    if sub.empty or force:
        try:
            from .config import DATASETS as _DS
            ths_kind = str(getattr(_DS.get(dataset), "ths_kind", None) or "industry")
        except Exception:  # noqa: BLE001
            ths_kind = "industry"
        cons = fetch_ths_members(str(sector_code), kind=ths_kind)
        if cons.empty:
            return sub.reset_index(drop=True) if not sub.empty else pd.DataFrame(columns=MEMBER_COLUMNS)
        target = latest_complete_trading_day(require_close=False)
        member_rows = pd.DataFrame({
            "sector_code": str(sector_code),
            "sector_name": sector_name,
            "stock_code": cons["stock_code"].astype(str).str.zfill(6),
            "stock_name": cons["stock_name"].astype(str),
        })
        _merge_members_file(dataset, member_rows)
        quote_rows = pd.DataFrame({
            "stock_code": cons["stock_code"].astype(str).str.zfill(6),
            "stock_name": cons["stock_name"].astype(str),
            "date": target,
            "price": cons["price"],
            "pct": cons["pct"],
            "volume": cons.get("volume"),
            "amount": cons["amount"],
            "pe_ttm": cons["pe_ttm"],
            "turnover_pct": cons["turnover_pct"],
            "vol_ratio": cons["vol_ratio"],
        })
        # 腾讯补齐/覆盖量价字段，保证写进本地报价缓存
        try:
            live = tencent_quotes(quote_rows["stock_code"].tolist())
            for i, code in quote_rows["stock_code"].items():
                q = live.get(str(code))
                if not q:
                    continue
                for src, dst in (
                    ("volume", "volume"),
                    ("amount", "amount"),
                    ("pe_ttm", "pe_ttm"),
                    ("turnover_pct", "turnover_pct"),
                    ("vol_ratio", "vol_ratio"),
                    ("price", "price"),
                    ("pct", "pct"),
                ):
                    if pd.notna(q.get(src)):
                        quote_rows.at[i, dst] = q[src]
                if q.get("stock_name"):
                    quote_rows.at[i, "stock_name"] = q["stock_name"]
        except Exception as e:  # noqa: BLE001
            log.warning("on-demand quote fill failed: %s", e)
        _merge_quotes_file(quote_rows)
        sub = member_rows
    if fetch_bars and not sub.empty:
        name_map = dict(zip(
            sub["stock_code"].astype(str).str.zfill(6),
            sub["stock_name"].astype(str),
        ))
        _ensure_stock_bars(
            sub["stock_code"].astype(str).str.zfill(6).tolist(),
            name_map,
            force=bool(force),
            force_days=int(force_days or 1),
        )
    return sub.reset_index(drop=True)


def sector_stock_bars(
    dataset: str,
    sector_name: str,
    sector_code: str = "",
    ensure: bool = False,
) -> pd.DataFrame:
    """板块成分股日 K（含 pct_change），供排名热力表使用。默认不联网。"""
    from .analytics import add_pct_change

    if ensure and sector_code:
        try:
            ensure_sector_members(dataset, sector_name, sector_code, fetch_bars=True)
        except Exception as e:  # noqa: BLE001
            log.warning("ensure_sector_members(%s) failed: %s", sector_name, e)
    members = load_members(dataset)
    if members.empty:
        return pd.DataFrame()
    sub = members[members["sector_name"] == sector_name]
    if sub.empty:
        return pd.DataFrame()
    codes = set(sub["stock_code"].astype(str).str.zfill(6))
    bars = load_stock_bars()
    if bars.empty:
        return pd.DataFrame()
    bars = bars[bars["code"].astype(str).str.zfill(6).isin(codes)].copy()
    if bars.empty:
        return pd.DataFrame()
    # 名称以成分表为准
    name_map = dict(zip(sub["stock_code"].astype(str).str.zfill(6), sub["stock_name"].astype(str)))
    bars["code"] = bars["code"].astype(str).str.zfill(6)
    bars["name"] = bars["code"].map(name_map).fillna(bars.get("name", ""))
    return add_pct_change(bars)


def sector_stock_table(
    dataset: str,
    sector_name: str,
    sector_code: str = "",
    refresh_quotes: bool = False,
    ensure: bool = False,
    regime_lookback: int = 10,
    rank_agg: str = "平均",
    down_custom: int = 30,
    ret_custom: int = 20,  # 兼容旧参数；展示列改由 prior_ret_windows
    force_bar_days: int = 1,
    near_ret_windows: tuple[int, ...] | list[int] | str | None = None,
    prior_ret_windows: tuple[int, ...] | list[int] | str | None = None,
) -> pd.DataFrame:
    """选中板块的同花顺成分股表。默认只读本地；``ensure=True`` 才联网补名单/缺日K。

    ``force_bar_days``：ensure 时已有成分强制重拉的 K 天数（默认 1，合并进本地）。
    ``near_ret_windows``：含最新日的近 N 日涨跌幅列（任意日数，1～120）。
    ``prior_ret_windows``：不含最新日的前 N 日涨跌幅列（任意日数，1～120）。
    """
    near_wins = normalize_near_ret_windows(
        near_ret_windows if near_ret_windows is not None else NEAR_RET_WINDOWS
    )
    prior_wins = normalize_prior_ret_windows(
        prior_ret_windows if prior_ret_windows is not None else PRIOR_RET_WINDOWS
    )
    members = load_members(dataset)
    sub = (
        members[members["sector_name"] == sector_name].copy()
        if not members.empty else pd.DataFrame()
    )
    # 仅显式 ensure 时联网（「拉取该板块」）：刷新名单 + 强制重拉 force_bar_days 天 K
    if ensure and sector_code:
        try:
            ensure_sector_members(
                dataset, sector_name, sector_code, fetch_bars=True, force=True,
                force_days=int(force_bar_days or 1),
            )
            members = load_members(dataset)
            sub = members[members["sector_name"] == sector_name].copy()
        except Exception as e:  # noqa: BLE001
            log.warning("ensure_sector_members(%s) failed: %s", sector_name, e)

    if sub.empty:
        return pd.DataFrame()
    codes = sub["stock_code"].astype(str).str.zfill(6).tolist()
    # 成分表名称为准并去空白，避免腾讯「诺 普 信」与排名索引对不上
    names = {
        str(c).zfill(6): _norm_stock_name(n)
        for c, n in zip(
            sub["stock_code"].astype(str).str.zfill(6),
            sub["stock_name"].astype(str),
        )
    }

    quotes = load_stock_quotes()
    qmap: dict[str, dict] = {}
    if not quotes.empty:
        for r in quotes.itertuples(index=False):
            qmap[str(r.stock_code).zfill(6)] = {
                "stock_name": _norm_stock_name(getattr(r, "stock_name", "")),
                "price": getattr(r, "price", float("nan")),
                "pct": getattr(r, "pct", float("nan")),
                "volume": getattr(r, "volume", float("nan")),
                "pe_ttm": getattr(r, "pe_ttm", float("nan")),
                "turnover_pct": getattr(r, "turnover_pct", float("nan")),
                "vol_ratio": getattr(r, "vol_ratio", float("nan")),
            }
    target = latest_complete_trading_day(require_close=False)
    # 显式拉取（refresh_quotes）时强制用腾讯刷新并回写本地；点选板块不走这里
    if refresh_quotes:
        try:
            live = tencent_quotes(codes)
            if live:
                rows = []
                for c, d in live.items():
                    qmap[c] = {**qmap.get(c, {}), **d}
                    rows.append({
                        "stock_code": c,
                        "stock_name": d.get("stock_name") or qmap[c].get("stock_name") or names.get(c, ""),
                        "date": target,
                        "price": d.get("price"),
                        "pct": d.get("pct"),
                        "volume": d.get("volume"),
                        "amount": d.get("amount"),
                        "pe_ttm": d.get("pe_ttm"),
                        "turnover_pct": d.get("turnover_pct"),
                        "vol_ratio": d.get("vol_ratio"),
                    })
                if rows:
                    _merge_quotes_file(pd.DataFrame(rows))
        except Exception as e:  # noqa: BLE001
            log.warning("live quotes failed: %s", e)

    from .analytics import add_pct_change

    bars = load_stock_bars()
    by_code: dict[str, pd.DataFrame] = {}
    pct_long = pd.DataFrame()
    if not bars.empty:
        code_set = set(codes)
        bars = bars[bars["code"].isin(code_set)].copy()
        mapped = bars["code"].map(names)
        bars["name"] = mapped.where(mapped.astype(str).str.len() > 0, bars.get("name", "")).map(
            _norm_stock_name
        )
        if not bars.empty:
            pct_long = add_pct_change(bars)
            # 只为需要算窗口涨跌的票建 by_code（已按 code 分组一次）
            for c, g in bars.groupby("code", sort=False):
                by_code[str(c)] = g.sort_values("date")

    sector_daily = _sector_index_daily_pct(dataset, sector_name)
    lb = max(3, min(int(regime_lookback or 10), 60))
    agg = rank_agg if rank_agg in RANK_AGG_MODES else "平均"
    rank_avg = (
        avg_intraday_sector_ranks(
            pct_long, windows=(3, 5, 10, 20, 30, 60, 100),
            prior_windows=(),
            prior_down_windows=PRIOR_DOWN_WINDOWS,
            sector_daily=sector_daily, regime_lookback=lb, agg=agg,
            down_lookbacks=(5, 10, 20),
            down_custom=int(down_custom or 30),
        )
        if not pct_long.empty else pd.DataFrame()
    )
    # 名称 → 排名行；再备一份去空白索引，防止历史脏名
    rank_by_name: dict[str, pd.Series] = {}
    if not rank_avg.empty:
        for nm, row in rank_avg.iterrows():
            key = _norm_stock_name(nm)
            if key:
                rank_by_name[key] = row

    dn_custom_n = max(3, min(int(down_custom or 30), 120))
    ret_n = max(2, min(int(ret_custom or 20), 120))
    prior_med_cols = [f"前{w}日中位" for w in PRIOR_MEDIAN_WINDOWS]
    prior_dn_cols = [f"前{w}日跌中位" for w in PRIOR_DOWN_WINDOWS]
    prior_dn_pct_cols = [f"前{w}日跌中幅" for w in PRIOR_DOWN_WINDOWS]
    rank_cols = (
        [f"{w}日均排名" for w in (3, 5, 10, 20, 30, 60, 100)]
        + ["跌5日均排名", "跌10日均排名", "跌20日均排名", "跌自定均排名"]
        + prior_med_cols
        + prior_dn_cols
        + prior_dn_pct_cols
    )
    rows = []
    for code in codes:
        q = qmap.get(code, {})
        g = by_code.get(code)
        # 成分表名称优先，避免报价脏名导致排名列全空
        name = names.get(code) or _norm_stock_name(q.get("stock_name")) or code
        yret = ret3 = float("nan")
        prior_rets: dict[str, float] = {f"前{int(w)}日涨跌幅%": float("nan") for w in prior_wins}
        near_rets: dict[str, float] = {f"近{int(w)}日涨跌幅%": float("nan") for w in near_wins}
        # 当日涨跌幅与右侧 K 线同源：本地收盘价连涨跌，不用同花顺报价 pct（口径常不一致）
        day_pct = float("nan")
        if g is not None and not g.empty:
            closes = g.set_index("date")["close"].astype(float)
            if len(closes) >= 2:
                day_pct = float(closes.iloc[-1] / closes.iloc[-2] - 1.0) * 100.0
            # 昨日 = 上一交易日相对再前一日收盘的涨跌幅
            if len(closes) >= 3:
                yret = float(closes.iloc[-2] / closes.iloc[-3] - 1.0) * 100.0
            # 前 N 日（不含最新日）+ 近 N 日（含最新日）；3日涨跌幅固定算，供综合分
            for w in prior_wins:
                prior_rets[f"前{int(w)}日涨跌幅%"] = _window_return(closes, int(w), prior=True)
            ret3 = _window_return(closes, 3, prior=True)
            for w in near_wins:
                near_rets[f"近{int(w)}日涨跌幅%"] = _window_return(closes, int(w), prior=False)
            if pd.isna(q.get("volume")) and "volume" in g.columns and pd.notna(g.iloc[-1]["volume"]):
                q["volume"] = float(g.iloc[-1]["volume"])
            if pd.isna(q.get("price")):
                q["price"] = float(closes.iloc[-1])
        if pd.isna(day_pct):
            day_pct = q.get("pct")  # 无 K 时才回退报价
        rank_vals: dict[str, float] = {col: float("nan") for col in rank_cols}
        r_up = r_dn = float("nan")
        rank_row = rank_by_name.get(_norm_stock_name(name))
        if rank_row is not None:
            for col in rank_cols:
                if col in rank_row.index and pd.notna(rank_row.get(col)):
                    rank_vals[col] = float(rank_row.get(col))
            if "涨日均排名" in rank_row.index and pd.notna(rank_row.get("涨日均排名")):
                r_up = float(rank_row.get("涨日均排名"))
            if "跌日均排名" in rank_row.index and pd.notna(rank_row.get("跌日均排名")):
                r_dn = float(rank_row.get("跌日均排名"))
        rows.append({
            "代码": code,
            "名称": name,
            "当日涨跌幅%": day_pct,
            "昨日涨跌幅%": yret,
            "市盈率": q.get("pe_ttm"),
            "成交量": q.get("volume"),
            "换手率%": q.get("turnover_pct"),
            "量比": q.get("vol_ratio"),
            "3日涨跌幅%": ret3,  # 综合分专用（始终计算）
            **prior_rets,
            **near_rets,
            **rank_vals,
            "涨日均排名": r_up,
            "跌日均排名": r_dn,
        })
    out = pd.DataFrame(rows)
    if out.empty:
        return out
    # 前3日跌幅得分（跌越多越高）；综合分 = 跌幅得分 − 前3日聚合位（跟随 rank_agg，越低越好）
    # 前3日综合2 = 前3日跌幅得分 − 前日涨跌幅得分（昨日涨跌幅同口径得分，跌越多分越高）
    ret3 = pd.to_numeric(out.get("3日涨跌幅%"), errors="coerce")
    med3 = pd.to_numeric(out.get("前3日中位"), errors="coerce")
    yret = pd.to_numeric(out.get("昨日涨跌幅%"), errors="coerce")
    ret3_score = ret3.rank(ascending=False, method="min")
    yret_score = yret.rank(ascending=False, method="min")
    out["前3日涨幅得分"] = ret3_score
    out["前日涨跌幅得分"] = yret_score
    out["前3日综合分"] = ret3_score - med3
    out["前3日综合2"] = ret3_score - yret_score
    # 近 5/10/100 日与板块同涨同跌相似度（%）
    try:
        sim_df = sector_stock_similarity_multi(
            pct_long, sector_daily, windows=SECTOR_SIM_WINDOWS,
        )
        names_norm = [_norm_stock_name(n) for n in out["名称"].astype(str)]
        for w in SECTOR_SIM_WINDOWS:
            col = f"{int(w)}日板块相似%"
            if sim_df is None or sim_df.empty or col not in sim_df.columns:
                out[col] = float("nan")
                continue
            s = sim_df[col]
            sim_map = {
                _norm_stock_name(k): float(v)
                for k, v in s.items()
                if pd.notna(v)
            }
            out[col] = [sim_map.get(n, float("nan")) for n in names_norm]
        # 兼容旧列名：板块相似% = 100日
        if "100日板块相似%" in out.columns:
            out["板块相似%"] = out["100日板块相似%"]
    except Exception as e:  # noqa: BLE001
        log.warning("sector similarity failed: %s", e)
        for w in SECTOR_SIM_WINDOWS:
            out[f"{int(w)}日板块相似%"] = float("nan")
        out["板块相似%"] = float("nan")
    # 当日/昨日日期与 K 线一致：以本地个股 K 最后两根交易日为准
    bar_dates: list[pd.Timestamp] = []
    if not bars.empty and "date" in bars.columns:
        bar_dates = sorted(
            pd.DatetimeIndex(pd.to_datetime(bars["date"], errors="coerce").dropna()).unique()
        )
    asof_day = pd.Timestamp(bar_dates[-1]) if bar_dates else pd.Timestamp(target)
    yday = pd.Timestamp(bar_dates[-2]) if len(bar_dates) >= 2 else None
    meta = {
        "涨日天数": (rank_avg.attrs.get("涨日天数") if getattr(rank_avg, "attrs", None) else None),
        "跌日天数": (rank_avg.attrs.get("跌日天数") if getattr(rank_avg, "attrs", None) else None),
        "涨跌统计日数": lb,
        "排名聚合": agg,
        "跌5日天数": (rank_avg.attrs.get("跌5日天数") if getattr(rank_avg, "attrs", None) else None),
        "跌10日天数": (rank_avg.attrs.get("跌10日天数") if getattr(rank_avg, "attrs", None) else None),
        "跌20日天数": (rank_avg.attrs.get("跌20日天数") if getattr(rank_avg, "attrs", None) else None),
        "跌自定日数": dn_custom_n,
        "跌自定天数": (rank_avg.attrs.get("跌自定天数") if getattr(rank_avg, "attrs", None) else None),
        "自定涨跌日数": ret_n,
        "涨跌幅口径": "prior",  # 2/3/5/10/自定：不含最新交易日
        "名称口径": "norm",  # 去空白，成分表名优先
        "前3日得分口径": "dn_minus_med",  # 综合=跌幅得分−前3日聚合位；综合2=跌幅得分−前日涨跌幅得分
        "板块相似口径": "dir5_10_100",  # 近5/10/100日与板块同向涨跌占比
        "当日日期": pd.Timestamp(asof_day).strftime("%Y-%m-%d") if asof_day is not None and not pd.isna(asof_day) else None,
        "昨日日期": pd.Timestamp(yday).strftime("%Y-%m-%d") if yday is not None and not pd.isna(yday) else None,
        "当日来源": "bars",
        **{
            f"前{w}日跌天数": (
                rank_avg.attrs.get(f"前{w}日跌天数") if getattr(rank_avg, "attrs", None) else None
            )
            for w in PRIOR_DOWN_WINDOWS
        },
    }
    # 默认：3日均排名越好（数值越小）越靠前，看股性
    if out["3日均排名"].notna().any():
        out = out.sort_values("3日均排名", ascending=True, na_position="last").reset_index(drop=True)
    elif out["5日均排名"].notna().any():
        out = out.sort_values("5日均排名", ascending=True, na_position="last").reset_index(drop=True)
    else:
        out = out.sort_values("当日涨跌幅%", ascending=False, na_position="last").reset_index(drop=True)
    out.attrs.update({k: v for k, v in meta.items() if v is not None})
    return out
