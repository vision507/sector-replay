"""Local parquet cache with incremental updates.

Files (under data/cache/):
  <dataset>_bars.parquet   long-format daily bars (BAR_COLUMNS)
  <dataset>_sectors.csv    sector list (code, name, parent)
"""
from __future__ import annotations

import logging
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

import pandas as pd

from . import sources
from . import stocks as stock_data
from .config import BAR_COLUMNS, CACHE_DIR, DATASETS, DEMO_DIR, DOWNLOAD_WORKERS, GAPFILL_DAYS, KEEP_SINCE, ensure_dirs
from .trade_calendar import latest_complete_trading_day

log = logging.getLogger(__name__)
Progress = Callable[[int, int, str], None]


def bars_path(dataset: str) -> Path:
    return CACHE_DIR / f"{dataset}_bars.parquet"


def sectors_path(dataset: str) -> Path:
    return CACHE_DIR / f"{dataset}_sectors.csv"


def demo_path(dataset: str) -> Path:
    return DEMO_DIR / f"{dataset}_demo.csv"


def load_cached_bars(dataset: str) -> pd.DataFrame:
    p = bars_path(dataset)
    if not p.exists():
        return pd.DataFrame(columns=BAR_COLUMNS)
    df = pd.read_parquet(p)
    df["date"] = pd.to_datetime(df["date"])
    return df


def save_bars(dataset: str, df: pd.DataFrame) -> None:
    ensure_dirs()
    df = df.drop_duplicates(["code", "date"], keep="last").sort_values(["code", "date"])
    tmp = bars_path(dataset).with_suffix(".tmp")
    df.reset_index(drop=True).to_parquet(tmp, index=False)
    tmp.replace(bars_path(dataset))


def load_demo_bars(dataset: str) -> pd.DataFrame:
    p = demo_path(dataset)
    if not p.exists():
        return pd.DataFrame(columns=BAR_COLUMNS)
    df = pd.read_csv(p, dtype={"code": str}, parse_dates=["date"])
    return df


def load_bars(dataset: str) -> tuple[pd.DataFrame, str]:
    """Return (bars, origin) where origin is 'cache' or 'demo'."""
    df = load_cached_bars(dataset)
    if not df.empty:
        return df, "cache"
    return load_demo_bars(dataset), "demo"


@dataclass
class UpdateResult:
    dataset: str
    provider: str
    sectors: int = 0
    downloaded: int = 0
    skipped: int = 0
    new_rows: int = 0
    failed: list[str] = field(default_factory=list)
    stale: list[str] = field(default_factory=list)
    gapfilled: list[str] = field(default_factory=list)
    members: int = 0
    stock_bars: int = 0
    member_note: str = ""
    target: pd.Timestamp | None = None
    error: str | None = None

    def summary(self) -> str:
        if self.error:
            return f"[{self.dataset}] 更新失败: {self.error}"
        tgt = f"{self.target:%Y-%m-%d}" if self.target is not None else "—"
        return (
            f"[{self.dataset}] via {self.provider}: 目标日 {tgt}, {self.sectors} 个板块, "
            f"下载 {self.downloaded}, 已最新跳过 {self.skipped}, 新增 {self.new_rows} 行, "
            f"失败 {len(self.failed)}"
            + (f" ({', '.join(self.failed[:8])})" if self.failed else "")
            + (f"; 未更新到 {tgt} 共 {len(self.stale)} 个: {', '.join(self.stale[:12])}"
               + ("…" if len(self.stale) > 12 else "") if self.stale else "")
            + (f"; 已用申万指数分析接口补收盘价: {', '.join(self.gapfilled)}" if self.gapfilled else "")
            + (
                f"; 成分股 {self.members} 只"
                + (f", 个股K增量 {self.stock_bars} 行" if self.stock_bars else ", 个股K沿用本地")
                if self.members or (self.member_note and "未同步" not in self.member_note)
                else ""
            )
            + (f" ({self.member_note})" if self.member_note else "")
        )


def _providers(dataset: str, prefer: str):
    """Ordered list of (provider_name, list_fn, daily_fn) to try."""
    ds = DATASETS[dataset]
    if ds.provider == "em":
        return [("akshare-eastmoney", sources.em_sector_list, sources.em_daily)]
    if ds.provider == "ths":
        kind = ds.ths_kind or "industry"

        def _list():
            return sources.ths_sector_list(kind)

        def _daily(code: str, name: str, start: pd.Timestamp | None = None) -> pd.DataFrame:
            return sources.ths_daily(code, name, start, kind=kind)

        return [(f"tonghuashun-{kind}", _list, _daily)]
    if ds.provider != "sw":
        raise ValueError(f"{dataset} is not downloadable")
    lvl = ds.level
    ak_sw = ("akshare-sw", lambda: sources.sw_sector_list(lvl), sources.sw_daily)
    ts_sw = ("tushare-sw", lambda: sources.tushare_sw_sector_list(lvl), sources.tushare_sw_daily)
    if prefer == "tushare" and sources.tushare_available():
        return [ts_sw, ak_sw]
    return [ak_sw, ts_sw] if sources.tushare_available() else [ak_sw]


def update(
    dataset: str,
    prefer: str = "akshare",
    limit: int | None = None,
    force: bool = False,
    progress: Progress | None = None,
    workers: int = DOWNLOAD_WORKERS,
    refresh_today: bool = False,
    sync_members: bool = False,
) -> UpdateResult:
    """Download latest bars into the local cache.

    - 缺日：从断档次日增量补齐
    - 已到目标日：默认跳过（快）；``refresh_today=True`` 才重拉覆盖当日 K
    - ``force=True``：从 KEEP_SINCE 全量重拉
    - ``sync_members``：默认 False（不拉全市场成分股）；True 才全量同步名单/个股K
    """
    ensure_dirs()
    keep_since = pd.Timestamp(KEEP_SINCE)
    # 同花顺有 today.js，盘中也可更新「今天」；申万等仍等收盘定稿时刻
    prov = DATASETS[dataset].provider
    target = latest_complete_trading_day(require_close=(prov != "ths"))
    cached = load_cached_bars(dataset)
    last_by_code = cached.groupby("code")["date"].max().to_dict() if not cached.empty else {}

    errors = []
    for prov_name, list_fn, daily_fn in _providers(dataset, prefer):
        res = UpdateResult(dataset, prov_name, target=target)
        try:
            sectors = list_fn()
            if not limit:
                sectors.to_csv(sectors_path(dataset), index=False)
        except Exception as e:  # noqa: BLE001
            if not sectors_path(dataset).exists():
                errors.append(f"{prov_name}: {e}")
                continue
            log.warning("%s sector list failed (%s); using cached list", prov_name, e)
            sectors = pd.read_csv(sectors_path(dataset), dtype={"code": str}).fillna("")
        if limit:
            sectors = sectors.head(limit)
        res.sectors = len(sectors)
        new_parts = []
        todo = []
        for row in sectors.itertuples(index=False):
            last = last_by_code.get(row.code)
            if force or last is None:
                start = keep_since
            elif pd.Timestamp(last) < pd.Timestamp(target):
                start = pd.Timestamp(last) + pd.Timedelta(days=1)
            elif refresh_today:
                # 盘中覆盖当日价
                start = pd.Timestamp(target)
            else:
                res.skipped += 1
                continue
            todo.append((row.code, row.name, start))
        stop = threading.Event()

        def job(code: str, name: str, start: pd.Timestamp) -> pd.DataFrame | None:
            if stop.is_set():
                return None
            try:
                return daily_fn(code, name, start)
            except sources.RateLimited as e:
                stop.set()
                log.error("rate limited, stopping this run: %s", e)
            except Exception as e:  # noqa: BLE001
                log.warning("download %s failed: %s", name, e)
            return None

        # Eastmoney bans IPs quickly; 同花顺 similarly prefers low concurrency.
        prov = DATASETS[dataset].provider
        if prov == "em":
            n_workers = 1
        elif prov == "ths":
            n_workers = min(max(1, workers), 2)
        else:
            n_workers = max(1, workers)
        n_todo = len(todo)
        if progress and n_todo == 0:
            progress(res.skipped, res.sectors, f"板块K已最新，跳过 {res.skipped} 个")
        with ThreadPoolExecutor(n_workers) as pool:
            futs = {pool.submit(job, *t): (t[0], t[1]) for t in todo}
            for i, fut in enumerate(as_completed(futs), 1):
                code, name = futs[fut]
                if progress:
                    progress(i, max(n_todo, 1), name)
                bars = fut.result()
                if bars is None:
                    res.failed.append(name)
                    continue
                res.downloaded += 1
                last = bars["date"].max() if not bars.empty else last_by_code.get(code)
                if last is None or pd.isna(last) or last < target:
                    res.stale.append(name)
                if not bars.empty:
                    new_parts.append(bars)
                    res.new_rows += len(bars)
        merged = pd.concat([cached, *new_parts], ignore_index=True) if new_parts else cached
        if prov_name == "akshare-sw" and not merged.empty:
            filled = _gapfill_stale(DATASETS[dataset].level, merged, sectors, target)
            if not filled.empty:
                merged = pd.concat([merged, filled], ignore_index=True)
                res.new_rows += len(filled)
                res.gapfilled = filled["name"].drop_duplicates().tolist()
        if new_parts or res.gapfilled:
            # Sector names can be renamed upstream; keep the latest name per code.
            latest_names = merged.sort_values("date").groupby("code")["name"].last()
            merged["name"] = merged["code"].map(latest_names)
            save_bars(dataset, merged[merged["date"] >= keep_since])
        # 成分股默认不同步；需 sync_members=True 或单独调用 update_stocks
        if DATASETS[dataset].provider == "ths" and sync_members:
            _apply_members_sync(res, dataset, sectors, progress)
        elif DATASETS[dataset].provider == "ths":
            res.member_note = "未同步成分股（请用「更新个股」）"
        return res
    return UpdateResult(dataset, "none", error="; ".join(errors)[:500] or "no provider")


def _apply_members_sync(
    res: UpdateResult,
    dataset: str,
    sectors: pd.DataFrame,
    progress: Progress | None,
) -> None:
    try:
        if progress:
            progress(0, max(len(sectors), 1), "同步成分股…")
        stock_sum = stock_data.update_members_and_stocks(
            dataset, sectors, progress=progress,
        )
        res.members = int(stock_sum.get("members") or 0)
        res.stock_bars = int(stock_sum.get("bars") or 0)
        fails = stock_sum.get("failed_sectors") or []
        fail_stk = stock_sum.get("failed_stocks") or []
        notes = []
        if stock_sum.get("error"):
            notes.append(str(stock_sum["error"]))
        if fails:
            notes.append(
                f"成分失败 {len(fails)}: {', '.join(fails[:6])}"
                + ("…" if len(fails) > 6 else "")
            )
        if fail_stk:
            notes.append(f"补K失败 {len(fail_stk)}")
        if not res.members and not notes:
            notes.append("未拉到成分股")
        res.member_note = "；".join(notes)
    except Exception as e:  # noqa: BLE001
        log.warning("members/stocks update failed: %s", e)
        res.member_note = f"成分股更新失败: {e}"


def update_stocks(
    dataset: str,
    progress: Progress | None = None,
    limit: int | None = None,
) -> UpdateResult:
    """只更新成分股名单/报价 + 个股 K 增量（不拉板块指数）。"""
    ensure_dirs()
    if DATASETS[dataset].provider != "ths":
        return UpdateResult(dataset, "none", error="仅同花顺数据集支持更新个股")
    target = latest_complete_trading_day(require_close=False)
    res = UpdateResult(dataset, "tonghuashun-stocks", target=target)
    sp = sectors_path(dataset)
    if sp.exists():
        sectors = pd.read_csv(sp, dtype={"code": str}).fillna("")
    else:
        try:
            _, list_fn, _ = _providers(dataset, "akshare")[0]
            sectors = list_fn()
            sectors.to_csv(sp, index=False)
        except Exception as e:  # noqa: BLE001
            return UpdateResult(dataset, "none", error=f"无板块列表，请先更新板块: {e}")
    if limit:
        sectors = sectors.head(limit)
    res.sectors = len(sectors)
    _apply_members_sync(res, dataset, sectors, progress)
    return res


def _gapfill_stale(level: int, merged: pd.DataFrame, sectors: pd.DataFrame, target: pd.Timestamp) -> pd.DataFrame:
    """Fill holes (vs. dates other sectors have, plus `target`) within the last GAPFILL_DAYS
    from the 申万指数分析 API, one request per affected sector."""
    win_start = max(pd.Timestamp(KEEP_SINCE), target - pd.Timedelta(days=GAPFILL_DAYS))
    in_win = merged[merged["date"] >= win_start]
    market_days = set(pd.DatetimeIndex(in_win["date"].unique())) | {target}
    by_code = {c: set(pd.DatetimeIndex(s)) for c, s in in_win.groupby("code")["date"]}
    first_seen = merged.groupby("code")["date"].min()
    parts = []
    for code, name in sectors[["code", "name"]].itertuples(index=False):
        have = by_code.get(code, set())
        floor = max(win_start, first_seen.get(code, win_start))
        missing = sorted(d for d in market_days if d >= floor and d not in have)
        if not missing:
            continue
        try:
            got = sources.sw_analysis_by_code(level, code, name, pd.Timestamp(missing[0]), target)
        except Exception as e:  # noqa: BLE001
            log.warning("gap-fill %s failed: %s", name, e)
            continue
        parts.append(got[got["date"].isin(missing)])
    parts = [p for p in parts if not p.empty]
    return pd.concat(parts, ignore_index=True) if parts else pd.DataFrame(columns=BAR_COLUMNS)


def write_demo_fixture(dataset: str, days: int = 60, sectors: int | None = None) -> Path:
    """Snapshot the tail of the cache into data/demo so the UI works offline."""
    df = load_cached_bars(dataset)
    if df.empty:
        raise RuntimeError(f"no cached bars for {dataset}")
    dates = sorted(df["date"].unique())[-(days + 1):]
    df = df[df["date"].isin(dates)]
    if sectors:
        keep = df["code"].drop_duplicates().head(sectors)
        df = df[df["code"].isin(keep)]
    ensure_dirs()
    out = demo_path(dataset)
    df.assign(date=df["date"].dt.strftime("%Y-%m-%d")).to_csv(out, index=False, float_format="%.4f")
    return out
