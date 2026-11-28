"""Daily pct change, sector x date pivot, and per-day ranking grid."""
from __future__ import annotations

import numpy as np
import pandas as pd

from .config import APP_DIR


MAX_BAR_GAP_DAYS = 15  # longer than any exchange holiday; bigger gaps mean missing data


def add_pct_change(bars: pd.DataFrame) -> pd.DataFrame:
    """pct_change (%) per sector computed from consecutive closes on the full cached history,
    so the first day of any lookback window still has a value."""
    df = bars.sort_values(["code", "date"]).copy()
    g = df.groupby("code")
    df["pct_change"] = g["close"].pct_change() * 100
    df.loc[g["date"].diff() > pd.Timedelta(days=MAX_BAR_GAP_DAYS), "pct_change"] = float("nan")
    return df


def missing_trading_days(pct: pd.DataFrame, calendar: pd.DatetimeIndex, dates: list[pd.Timestamp]) -> dict[str, str]:
    """{date_after_gap: missing_dates} for exchange trading days absent from the data inside the window,
    i.e. columns whose pct_change spans more than one session."""
    if not dates:
        return {}
    have = set(pd.DatetimeIndex(pct["date"].unique()))
    cal = [d for d in calendar if dates[0] - pd.Timedelta(days=MAX_BAR_GAP_DAYS) < d <= dates[-1]]
    out, pending = {}, []
    for d in cal:
        if d not in have:
            pending.append(d.strftime("%Y-%m-%d"))
        elif pending:
            if d >= dates[0]:
                out[d.strftime("%Y-%m-%d")] = ", ".join(pending)
            pending = []
    return out


def pivot_pct(pct: pd.DataFrame, dates: list[pd.Timestamp] | None = None) -> pd.DataFrame:
    """index=板块, columns=交易日, values=当日涨跌幅(%)."""
    df = pct if dates is None else pct[pct["date"].isin(dates)]
    pv = df.pivot_table(index="name", columns="date", values="pct_change", aggfunc="last")
    pv = pv.reindex(sorted(pv.columns), axis=1)
    pv.columns = [c.strftime("%Y-%m-%d") for c in pv.columns]
    pv.index.name = "板块"
    pv.columns.name = "交易日"
    return pv


def window_dates(pct: pd.DataFrame, lookback: int, end: pd.Timestamp | None = None) -> list[pd.Timestamp]:
    valid = pct.dropna(subset=["pct_change"])
    dates = sorted(valid["date"].unique())
    if end is not None:
        dates = [d for d in dates if d <= end]
    return [pd.Timestamp(d) for d in dates[-lookback:]]


def rank_grid(pv: pd.DataFrame, top_n: int, ascending: bool = False) -> dict[str, list[tuple[str, float]]]:
    """For each date column: [(sector, pct), ...] sorted by pct (desc = 涨幅榜), rank 1 first."""
    grid = {}
    for col in pv.columns:
        s = pv[col].dropna().sort_values(ascending=ascending).head(top_n)
        grid[col] = list(zip(s.index.tolist(), s.round(2).tolist()))
    return grid


def rank_table(pv: pd.DataFrame, top_n: int, ascending: bool = False) -> pd.DataFrame:
    """Long-form ranking: date, rank, sector, pct_change."""
    rows = []
    for d, items in rank_grid(pv, top_n, ascending).items():
        rows += [(d, i, name, pct) for i, (name, pct) in enumerate(items, 1)]
    return pd.DataFrame(rows, columns=["date", "rank", "sector", "pct_change"])


def topn_frequency(pv: pd.DataFrame, top_n: int) -> pd.DataFrame:
    """How often each sector entered the daily top-N in the window, plus cumulative return."""
    ranks = pv.rank(axis=0, ascending=False, method="min")
    hits = (ranks <= top_n).sum(axis=1)
    cum = ((1 + pv.fillna(0) / 100).prod(axis=1) - 1) * 100
    out = pd.DataFrame({"上榜次数": hits, "平均排名": ranks.mean(axis=1).round(1), "区间涨跌幅%": cum.round(2)})
    return out.sort_values(["上榜次数", "区间涨跌幅%"], ascending=False)


def rolling_cum_rank(
    pct: pd.DataFrame,
    end: pd.Timestamp | str | None,
    window: int,
    top_k: int = 15,
) -> pd.DataFrame:
    """滚动区间涨幅排行：截止 end 向前 window 个交易日的复利涨跌幅 Top-K。"""
    end_ts = pd.Timestamp(end) if end is not None else None
    dates = window_dates(pct, window, end_ts)
    if not dates:
        return pd.DataFrame(columns=["名次", "板块", "区间涨跌幅%", "有效天数"])
    pv = pivot_pct(pct, dates)
    cum = ((1.0 + pv.fillna(0.0) / 100.0).prod(axis=1) - 1.0) * 100.0
    valid = pv.notna().sum(axis=1)
    out = pd.DataFrame({"板块": cum.index, "区间涨跌幅%": cum.round(2), "有效天数": valid.astype(int)})
    out = out.sort_values("区间涨跌幅%", ascending=False, na_position="last").head(top_k).reset_index(drop=True)
    out.insert(0, "名次", range(1, len(out) + 1))
    return out


def rolling_strength_rank(
    pct: pd.DataFrame,
    end: pd.Timestamp | str | None,
    window: int,
    hit_n: int = 15,
    top_k: int = 15,
    score_base: int = 16,
) -> pd.DataFrame:
    """滚动强度排行：窗口内进入日涨幅前 hit_n 的次数为主，附带名次加权得分。"""
    end_ts = pd.Timestamp(end) if end is not None else None
    dates = window_dates(pct, window, end_ts)
    if not dates:
        return pd.DataFrame(columns=["名次", "板块", "上榜次数", "强度得分", "最好名次", "区间涨跌幅%"])
    pv = pivot_pct(pct, dates)
    ranks = pv.rank(axis=0, ascending=False, method="min")
    in_top = ranks <= hit_n
    day_score = (score_base - ranks).where(in_top, 0.0)
    score = day_score.sum(axis=1)
    hits = in_top.sum(axis=1)
    best = ranks.where(in_top).min(axis=1)
    cum = ((1.0 + pv.fillna(0.0) / 100.0).prod(axis=1) - 1.0) * 100.0
    out = pd.DataFrame({
        "板块": score.index,
        "上榜次数": hits.astype(int),
        "强度得分": score.round(0).astype(int),
        "最好名次": best,
        "区间涨跌幅%": cum.round(2),
    })
    out = out[out["上榜次数"] > 0].copy()
    out = out.sort_values(
        ["上榜次数", "强度得分", "最好名次", "区间涨跌幅%"],
        ascending=[False, False, True, False],
        na_position="last",
    ).head(top_k).reset_index(drop=True)
    out.insert(0, "名次", range(1, len(out) + 1))
    if "最好名次" in out.columns:
        out["最好名次"] = out["最好名次"].apply(lambda x: int(x) if pd.notna(x) else None)
    return out


def rolling_window_returns(pv: pd.DataFrame, window: int) -> pd.DataFrame:
    """Each column D = cumulative return (%) over trailing `window` days ending on D."""
    if window < 1:
        raise ValueError("window must be >= 1")
    rets = 1.0 + pv.fillna(0.0) / 100.0
    log_r = np.log(rets.clip(lower=1e-12))
    cum_log = log_r.T.rolling(window=window, min_periods=1).sum().T
    return ((np.exp(cum_log) - 1.0) * 100.0).astype(float).round(2)


def rolling_return_leaderboard(
    pv: pd.DataFrame,
    window: int,
    show_dates: list[str] | None = None,
    list_n: int = 3,
    ascending: bool = False,
) -> pd.DataFrame:
    """Per end-date top list by trailing-window cumulative return."""
    cum = rolling_window_returns(pv, window)
    dates = list(cum.columns) if show_dates is None else [d for d in show_dates if d in cum.columns]
    all_dates = list(cum.columns)
    rows = []
    for d in dates:
        i = all_dates.index(d)
        start_i = max(0, i - window + 1)
        span = f"{all_dates[start_i]}~{d}" if start_i < i else d
        s = cum[d].dropna().sort_values(ascending=ascending).head(list_n)
        for rank, (name, val) in enumerate(s.items(), 1):
            rows.append((d, rank, name, float(val), span))
    return pd.DataFrame(rows, columns=["date", "rank", "sector", "cum_pct", "window_span"])


def rolling_topn_strength(
    pv: pd.DataFrame,
    window: int,
    top_n: int,
    ascending: bool = False,
) -> dict[str, pd.DataFrame]:
    """Rolling strength matrices (sector × date): hits / pct_sum / score."""
    if window < 1:
        raise ValueError("window must be >= 1")
    ranks = pv.rank(axis=0, ascending=ascending, method="min")
    in_top = ranks <= top_n
    hit_pct = pv.where(in_top, 0.0).fillna(0.0)
    weight = (top_n + 1 - ranks).where(in_top, 0.0).fillna(0.0)

    def _roll(mat: pd.DataFrame) -> pd.DataFrame:
        return mat.T.rolling(window=window, min_periods=1).sum().T

    hits = _roll(in_top.astype(float))
    pct_sum = _roll(hit_pct)
    score = _roll(weight)
    return {
        "hits": hits.round(0).astype(int),
        "pct_sum": pct_sum.round(2),
        "score": score.round(1),
    }


def rolling_hit_leaderboard(
    pv: pd.DataFrame,
    window: int,
    top_n: int,
    show_dates: list[str] | None = None,
    list_n: int = 3,
    ascending: bool = False,
    sort_by: str = "hits",
) -> pd.DataFrame:
    """Per end-date leaderboard by rolling strength (default: 上榜次数)."""
    mats = rolling_topn_strength(pv, window, top_n, ascending=ascending)
    key = {"pct_sum": "pct_sum", "score": "score", "hits": "hits"}.get(sort_by, "hits")
    primary = mats[key]
    dates = list(primary.columns) if show_dates is None else [d for d in show_dates if d in primary.columns]
    all_dates = list(primary.columns)
    rows = []
    for d in dates:
        i = all_dates.index(d)
        start_i = max(0, i - window + 1)
        span = f"{all_dates[start_i]}~{d}" if start_i < i else d
        order = primary[d].sort_values(ascending=False)
        order = order[mats["hits"][d] > 0].head(list_n)
        for rank, name in enumerate(order.index, 1):
            rows.append(
                (
                    d,
                    rank,
                    name,
                    int(mats["hits"].at[name, d]),
                    float(mats["pct_sum"].at[name, d]),
                    float(mats["score"].at[name, d]),
                    span,
                )
            )
    return pd.DataFrame(
        rows, columns=["date", "rank", "sector", "hits", "pct_sum", "score", "window_span"]
    )


def sector_breadth_by_date(pv: pd.DataFrame) -> dict[str, tuple[int, int, int]]:
    """Per date: (上涨, 下跌, 平盘) from sector×date pct pivot."""
    out: dict[str, tuple[int, int, int]] = {}
    for col in pv.columns:
        s = pv[col].dropna()
        out[str(col)] = (int((s > 0).sum()), int((s < 0).sum()), int((s == 0).sum()))
    return out


def index_daily_returns(
    closes: pd.Series,
    show_dates: list[str] | None = None,
) -> dict[str, float]:
    if closes.empty:
        return {}
    s = closes.sort_index()
    s.index = pd.DatetimeIndex(s.index).strftime("%Y-%m-%d")
    pct = s.pct_change() * 100
    dates = list(pct.index) if show_dates is None else [d for d in show_dates if d in pct.index]
    return {d: float(pct[d]) for d in dates if pd.notna(pct[d])}


def index_window_returns(
    closes: pd.Series,
    window: int,
    show_dates: list[str] | None = None,
) -> dict[str, float]:
    if closes.empty or window < 1:
        return {}
    s = closes.sort_index()
    s.index = pd.DatetimeIndex(s.index).strftime("%Y-%m-%d")
    pct = s.pct_change() * 100
    pv = pd.DataFrame([pct.values], index=["上证指数"], columns=list(pct.index))
    cum = rolling_window_returns(pv, window)
    dates = list(cum.columns) if show_dates is None else [d for d in show_dates if d in cum.columns]
    return {d: float(cum.at["上证指数", d]) for d in dates if pd.notna(cum.at["上证指数", d])}


def board_to_ret_grid(board: pd.DataFrame) -> dict[str, list[tuple[str, float]]]:
    """{date: [(sector, cum_pct), ...]} ranked."""
    out: dict[str, list[tuple[str, float]]] = {}
    if board.empty:
        return out
    for d, g in board.groupby("date", sort=False):
        g = g.sort_values("rank")
        out[str(d)] = [(str(r.sector), float(r.cum_pct)) for r in g.itertuples(index=False)]
    return out


def board_to_roll_grid(board: pd.DataFrame) -> dict[str, list[tuple[str, int, float]]]:
    """{date: [(sector, hits, pct_sum), ...]} ranked."""
    out: dict[str, list[tuple[str, int, float]]] = {}
    if board.empty:
        return out
    for d, g in board.groupby("date", sort=False):
        g = g.sort_values("rank")
        out[str(d)] = [
            (str(r.sector), int(r.hits), float(r.pct_sum)) for r in g.itertuples(index=False)
        ]
    return out


# ---------------------------------------------------------------- 全板块三日综合筛选
PRIOR_RET_WS = (2, 3, 5, 10)
NEAR_RET_WS = (2, 3, 5, 10)
AVG_RANK_WS = (3, 5, 10, 20)
PRIOR_MED_WS = (3, 5, 10, 30)


def _cum_ret_from_pct(pv: pd.DataFrame, cols: list[str]) -> pd.Series:
    """对给定日涨跌幅列做复利累计（%）；缺任一日则 NaN。"""
    if not cols:
        return pd.Series(np.nan, index=pv.index, dtype=float)
    sub = pv.reindex(columns=cols)
    ok = sub.notna().all(axis=1)
    cum = ((1.0 + sub.fillna(0.0) / 100.0).prod(axis=1) - 1.0) * 100.0
    return cum.where(ok)


def sector_screen_table(
    pct: pd.DataFrame,
    end: pd.Timestamp | str | None = None,
    lookback: int = 120,
) -> pd.DataFrame:
    """全板块筛选表：口径对齐成分股「前3日跌幅得分 / 前3日中位 / 前3日综合分」。

    - 前N日涨跌幅：不含最新交易日的前 N 日复利涨跌幅
    - 近N日涨跌幅：含最新交易日
    - N日均排名：含最新日，全日全市场日涨跌幅排名均值（1=当日最强）
    - 前N日中位：不含最新日，日排名中位数（越小股性越好）
    - 前3日涨幅得分：对「前3日涨跌幅」全市场 rank(ascending=False)，跌越多分越高
    - 前3日综合分：得分 − 前3日中位（越高越好：跌多且日常排名靠前）
    """
    empty_cols = [
        "代码", "名称", "当日涨跌幅%", "昨日涨跌幅%",
        *[f"{'前' if w in PRIOR_RET_WS else ''}{w}日涨跌幅%" for w in ()],
        "2日涨跌幅%", "3日涨跌幅%", "五日涨跌幅%", "十日涨跌幅%",
        *[f"近{w}日涨跌幅%" for w in NEAR_RET_WS],
        *[f"{w}日均排名" for w in AVG_RANK_WS],
        *[f"前{w}日中位" for w in PRIOR_MED_WS],
        "前3日涨幅得分", "前3日综合分",
    ]
    if pct is None or pct.empty or "pct_change" not in pct.columns:
        return pd.DataFrame(columns=empty_cols)

    end_ts = pd.Timestamp(end) if end is not None else None
    dates = window_dates(pct, int(lookback), end_ts)
    if len(dates) < 2:
        return pd.DataFrame(columns=empty_cols)

    pv = pivot_pct(pct, dates)
    if pv.empty:
        return pd.DataFrame(columns=empty_cols)

    # 日排名：1 = 当日涨幅最强
    ranks = pv.rank(axis=0, ascending=False, method="min")
    cols = list(pv.columns)
    last = cols[-1]
    yday = cols[-2] if len(cols) >= 2 else None
    prior = cols[:-1]

    code_map: dict[str, str] = {}
    if "name" in pct.columns and "code" in pct.columns:
        code_map = (
            pct.dropna(subset=["name"])
            .groupby("name", sort=False)["code"]
            .agg(lambda s: str(s.iloc[-1]))
            .to_dict()
        )

    out = pd.DataFrame(index=pv.index.copy())
    out.index.name = "名称"
    out["名称"] = out.index.astype(str)
    out["代码"] = out["名称"].map(lambda n: str(code_map.get(n, "") or ""))
    out["当日涨跌幅%"] = pd.to_numeric(pv[last], errors="coerce")
    out["昨日涨跌幅%"] = (
        pd.to_numeric(pv[yday], errors="coerce") if yday else float("nan")
    )

    # 前 N 日涨跌幅（不含最新日）——列名与成分股表对齐
    prior_map = {2: "2日涨跌幅%", 3: "3日涨跌幅%", 5: "五日涨跌幅%", 10: "十日涨跌幅%"}
    for w, col_name in prior_map.items():
        use = prior[-int(w) :] if prior else []
        out[col_name] = _cum_ret_from_pct(pv, use)

    for w in NEAR_RET_WS:
        use = cols[-int(w) :]
        out[f"近{w}日涨跌幅%"] = _cum_ret_from_pct(pv, use)

    for w in AVG_RANK_WS:
        use = cols[-int(w) :]
        out[f"{w}日均排名"] = ranks.reindex(columns=use).mean(axis=1, skipna=True)

    for w in PRIOR_MED_WS:
        use = prior[-int(w) :] if prior else []
        if use:
            out[f"前{w}日中位"] = ranks.reindex(columns=use).median(axis=1, skipna=True)
        else:
            out[f"前{w}日中位"] = np.nan

    ret3 = pd.to_numeric(out["3日涨跌幅%"], errors="coerce")
    med3 = pd.to_numeric(out["前3日中位"], errors="coerce")
    # 跌越多 → 分越高（与成分股同口径）
    score = ret3.rank(ascending=False, method="min")
    out["前3日涨幅得分"] = score
    out["前3日综合分"] = score - med3

    out.attrs["asof"] = last
    out.attrs["yday"] = yday or ""
    out.attrs["前3日得分口径"] = "dn_minus_med"
    # 稳定列顺序
    ordered = [
        "代码", "名称", "当日涨跌幅%", "昨日涨跌幅%",
        "2日涨跌幅%", "3日涨跌幅%", "五日涨跌幅%", "十日涨跌幅%",
        *[f"近{w}日涨跌幅%" for w in NEAR_RET_WS],
        *[f"{w}日均排名" for w in AVG_RANK_WS],
        *[f"前{w}日中位" for w in PRIOR_MED_WS],
        "前3日涨幅得分", "前3日综合分",
    ]
    return out.reset_index(drop=True)[ordered]


# ---------------------------------------------------------------- OCR sample (non-live)
OCR_BUNDLED = APP_DIR / "data" / "demo" / "ocr_sample_ranks.csv"


def load_ocr_sample() -> pd.DataFrame:
    """Screenshot-OCR top-15 lists (Eastmoney L1, Jul–Oct 2026). Only pct is known, no closes,
    and sectors outside the daily top-15 are missing — demo use only.

    Bundled under data/demo/ so the app runs fully offline without any Cursor store paths.
    """
    if not OCR_BUNDLED.exists():
        raise FileNotFoundError(
            f"缺少演示数据: {OCR_BUNDLED}。请确认整个 sector-replay 文件夹（含 data/）已完整复制。"
        )
    raw = pd.read_csv(OCR_BUNDLED, parse_dates=["date"])
    return pd.DataFrame(
        {"code": raw["sector"], "name": raw["sector"], "date": raw["date"], "pct_change": raw["pct_change"], "close": pd.NA}
    )
