"""自动寻找主线：周期内排行榜上榜次数最多者为主线，再按涨跌幅切阶段。

输入为带 pct_change 的长表（add_pct_change 后），以 end 为终点回看 lookback 个交易日，
或直接指定 start～end。
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

from .analytics import pivot_pct, window_dates

PHASE_ORDER = ("启动", "震荡", "拉升", "结束")


def daily_mainline_leaders(
    pv: pd.DataFrame,
    window: int,
    show_dates: list[str] | None = None,
    list_n: int = 1,
    hit_n: int = 10,
    min_hit_rate: float = 0.0,
) -> dict[str, list[tuple[str, float, int]]]:
    """每个交易日 D：近 `window` 日进日涨幅前 hit_n **次数最多**的板块（主线口径）。

    主线 = 排行榜出现次数最多；同次数时用窗口累计涨幅决胜。
    表内展示按次数取前 list_n，不再因「未达榜首 60%」留空（故事段识别仍另有门槛）。
    返回 {date: [(name, cum_pct, hits), ...]}，已按 hits 降序、cum 降序。
    """
    if pv.empty or window < 1:
        return {}
    from .analytics import rolling_window_returns

    cum = rolling_window_returns(pv, window)
    ranks = pv.rank(axis=0, ascending=False, method="min")
    in_top = (ranks <= hit_n).astype(float)
    hits = in_top.T.rolling(window=window, min_periods=1).sum().T
    dates = list(cum.columns) if show_dates is None else [d for d in show_dates if d in cum.columns]
    out: dict[str, list[tuple[str, float, int]]] = {}
    for d in dates:
        s_cum = cum[d]
        s_hits = hits[d]
        board = pd.DataFrame({"hits": s_hits, "cum": s_cum})
        board = board[board["hits"].fillna(0) > 0]
        if board.empty:
            # 极端情况：窗口内无人进过前 N，才留空
            out[d] = []
            continue
        if min_hit_rate > 0:
            i = list(cum.columns).index(d)
            span = min(window, i + 1)
            need = max(1, int(np.ceil(min_hit_rate * span)))
            filtered = board[board["hits"] >= need]
            if not filtered.empty:
                board = filtered
        top = board.sort_values(["hits", "cum"], ascending=[False, False]).head(list_n)
        out[d] = [
            (str(name), float(row["cum"]) if pd.notna(row["cum"]) else 0.0, int(row["hits"]))
            for name, row in top.iterrows()
        ]
    return out


@dataclass(frozen=True)
class MainlineParams:
    hit_n: int = 10
    stick_window: int = 10
    start_q: float = 0.75
    end_q: float = 0.50
    start_days: int = 3
    end_days: int = 3
    max_dd_pct: float = 8.0
    max_episodes: int = 3
    slope_window: int = 5
    min_phase_days: int = 2
    # 周期内至少上榜比例 / 相对榜首次数比例，过滤偶发上榜
    min_hit_rate: float = 0.25
    min_vs_leader: float = 0.60


def _stickiness(pv: pd.DataFrame, hit_n: int, window: int) -> pd.DataFrame:
    """Rolling stickiness = hit_rate * rank_quality over trailing `window` days."""
    ranks = pv.rank(axis=0, ascending=False, method="min")
    n_sec = max(int(pv.shape[0]), 1)
    in_top = ranks <= hit_n
    # quality: 1 at rank1 … ~0 at bottom of top-N; 0 outside
    quality = ((hit_n + 1 - ranks) / hit_n).where(in_top, 0.0).fillna(0.0)
    hit = in_top.astype(float)
    hit_rate = hit.T.rolling(window=window, min_periods=1).mean().T
    avg_q = quality.T.rolling(window=window, min_periods=1).mean().T
    return (hit_rate * avg_q).astype(float)


def _rolling_cum(pv: pd.DataFrame, window: int) -> pd.DataFrame:
    rets = 1.0 + pv.fillna(0.0) / 100.0
    log_r = np.log(rets.clip(lower=1e-12))
    cum_log = log_r.T.rolling(window=window, min_periods=1).sum().T
    return (np.exp(cum_log) - 1.0) * 100.0


def _cross_quantile(mat: pd.DataFrame, q: float) -> pd.Series:
    return mat.quantile(q, axis=0, interpolation="linear")


def _equity_curve(daily_pct: pd.Series) -> pd.Series:
    return (1.0 + daily_pct.fillna(0.0) / 100.0).cumprod()


def _phase_leader(
    pv: pd.DataFrame,
    dates: list[str],
    hit_n: int,
) -> tuple[str, int, float, float | None]:
    """Return (name, hits, cum_pct, best_rank) for the phase window."""
    sub = pv.reindex(columns=dates)
    if sub.shape[1] == 0:
        return "—", 0, 0.0, None
    ranks = sub.rank(axis=0, ascending=False, method="min")
    in_top = ranks <= hit_n
    hits = in_top.sum(axis=1).astype(int)
    cum = ((1.0 + sub.fillna(0.0) / 100.0).prod(axis=1) - 1.0) * 100.0
    best = ranks.where(in_top).min(axis=1)
    out = pd.DataFrame({"hits": hits, "cum": cum, "best": best})
    out = out[out["hits"] > 0]
    if out.empty:
        # fall back to cum leader even if never in top-N
        name = cum.sort_values(ascending=False).index[0]
        return str(name), 0, float(cum.loc[name]), None
    out = out.sort_values(["hits", "cum", "best"], ascending=[False, False, True])
    name = out.index[0]
    b = out.at[name, "best"]
    return str(name), int(out.at[name, "hits"]), float(out.at[name, "cum"]), (int(b) if pd.notna(b) else None)


def _merge_short_phases(phases: list[dict], min_days: int) -> list[dict]:
    if not phases:
        return phases
    out = [dict(phases[0])]
    for p in phases[1:]:
        if p["天数"] < min_days and out:
            prev = out[-1]
            # merge into previous
            prev["结束"] = p["结束"]
            prev["天数"] = int(
                (pd.Timestamp(prev["结束"]) - pd.Timestamp(prev["开始"])).days
            )  # placeholder; fix with date index later
            prev["_dates"] = prev.get("_dates", []) + p.get("_dates", [])
            prev["天数"] = len(prev["_dates"])
            # keep previous phase name; recompute metrics later
            prev["_dirty"] = True
        else:
            out.append(dict(p))
    # If first phase too short, merge into next
    if len(out) >= 2 and out[0]["天数"] < min_days:
        nxt = out[1]
        nxt["_dates"] = out[0].get("_dates", []) + nxt.get("_dates", [])
        nxt["开始"] = out[0]["开始"]
        nxt["天数"] = len(nxt["_dates"])
        nxt["_dirty"] = True
        out = out[1:]
    return out


def _split_phases(
    dates: list[str],
    daily_pct: pd.Series,
    in_top: pd.Series,
    params: MainlineParams,
) -> list[dict]:
    """Split one episode date span into 启动/震荡/拉升/结束."""
    n = len(dates)
    if n == 0:
        return []
    if n < params.min_phase_days * 2:
        return [{
            "阶段": "启动",
            "开始": dates[0],
            "结束": dates[-1],
            "天数": n,
            "_dates": list(dates),
        }]

    eq = _equity_curve(daily_pct.reindex(dates))
    peak_i = int(eq.values.argmax())
    # rally: best trailing slope_window cum return inside [0, peak_i]
    sw = min(params.slope_window, max(n, 1))
    rets = daily_pct.reindex(dates).fillna(0.0) / 100.0
    best_end = peak_i
    best_score = -1e18
    for end_i in range(sw - 1, peak_i + 1):
        start_i = end_i - sw + 1
        score = float((1.0 + rets.iloc[start_i : end_i + 1]).prod() - 1.0)
        hit_boost = float(in_top.reindex(dates).iloc[start_i : end_i + 1].mean())
        score = score + 0.02 * hit_boost
        if score > best_score:
            best_score = score
            best_end = end_i
    rally_end = best_end
    rally_start = max(0, rally_end - sw + 1)
    # expand rally while consecutive strong days
    while rally_start > 0 and in_top.reindex(dates).iloc[rally_start - 1]:
        # stop if equity slope turns flat/neg over last 3
        if rally_start <= 2:
            break
        seg = eq.iloc[rally_start - 1 : rally_end + 1]
        if float(seg.iloc[-1] / seg.iloc[0] - 1.0) < 0:
            break
        rally_start -= 1

    start_end = max(params.min_phase_days - 1, min(rally_start - 1, max(1, n // 5)))
    start_end = min(start_end, rally_start - 1) if rally_start > 0 else min(start_end, n - 1)
    start_end = max(0, start_end)

    phases: list[dict] = []

    def add(name: str, a: int, b: int) -> None:
        if b < a:
            return
        ds = dates[a : b + 1]
        phases.append({
            "阶段": name,
            "开始": ds[0],
            "结束": ds[-1],
            "天数": len(ds),
            "_dates": ds,
        })

    add("启动", 0, start_end)
    if rally_start > start_end + 1:
        add("震荡", start_end + 1, rally_start - 1)
    add("拉升", rally_start, rally_end)
    if peak_i > rally_end:
        # chop between rally and peak
        add("震荡", rally_end + 1, peak_i)
    if peak_i < n - 1:
        add("结束", peak_i + 1 if peak_i >= rally_end else max(peak_i, rally_end) + 1, n - 1)
    elif peak_i == n - 1 and rally_end < n - 1:
        # still near peak: trailing as 结束 only if sticky fading — else omit
        pass

    # Ensure coverage of full span without gaps/overlaps
    covered: set[str] = set()
    cleaned: list[dict] = []
    for p in phases:
        ds = [d for d in p["_dates"] if d not in covered]
        if not ds:
            continue
        covered.update(ds)
        cleaned.append({
            "阶段": p["阶段"],
            "开始": ds[0],
            "结束": ds[-1],
            "天数": len(ds),
            "_dates": ds,
        })
    missing = [d for d in dates if d not in covered]
    if missing:
        # attach missing days to nearest phase by time
        for d in missing:
            if cleaned:
                cleaned[-1]["_dates"].append(d)
                cleaned[-1]["结束"] = d
                cleaned[-1]["天数"] = len(cleaned[-1]["_dates"])
            else:
                cleaned.append({
                    "阶段": "启动",
                    "开始": d,
                    "结束": d,
                    "天数": 1,
                    "_dates": [d],
                })
        for p in cleaned:
            p["_dates"] = sorted(p["_dates"])
            p["开始"] = p["_dates"][0]
            p["结束"] = p["_dates"][-1]
            p["天数"] = len(p["_dates"])

    cleaned = _merge_short_phases(cleaned, params.min_phase_days)
    for p in cleaned:
        p["_dates"] = sorted(p.get("_dates") or [])
        if p["_dates"]:
            p["开始"] = p["_dates"][0]
            p["结束"] = p["_dates"][-1]
            p["天数"] = len(p["_dates"])
    return cleaned


def _detect_episodes_for_sector(
    dates: list[str],
    stick: pd.Series,
    q75: pd.Series,
    q50: pd.Series,
    rel_cum: pd.Series,
    equity: pd.Series,
    params: MainlineParams,
) -> list[tuple[int, int]]:
    """Return list of [start_idx, end_idx] inclusive episode spans."""
    n = len(dates)
    above = (stick >= q75) & (rel_cum > 0)
    episodes: list[tuple[int, int]] = []
    i = 0
    while i < n:
        # need start_days consecutive above
        if not bool(above.iloc[i]):
            i += 1
            continue
        j = i
        while j < n and bool(above.iloc[j]):
            j += 1
        if j - i < params.start_days:
            i = j
            continue
        start = i
        # extend until end condition
        end = j - 1
        peak_eq = float(equity.iloc[start : end + 1].max()) if end >= start else float(equity.iloc[start])
        k = end + 1
        weak = 0
        while k < n:
            peak_eq = max(peak_eq, float(equity.iloc[k]))
            dd = (float(equity.iloc[k]) / peak_eq - 1.0) * 100.0 if peak_eq > 0 else 0.0
            if stick.iloc[k] < q50.iloc[k]:
                weak += 1
            else:
                weak = 0
            end = k
            if weak >= params.end_days or dd <= -params.max_dd_pct:
                break
            k += 1
        episodes.append((start, end))
        i = end + 1
    return episodes


def detect_mainline_episodes(
    pct: pd.DataFrame,
    end: pd.Timestamp | str | None,
    lookback: int | None = None,
    start: pd.Timestamp | str | None = None,
    params: MainlineParams | None = None,
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """主线 = 周期内进日涨幅前 hit_n **次数最多**的板块；阶段按该板块涨跌幅路径切分。

    Prefer ``start``+``end`` date span when both given; otherwise back ``lookback``
    trading days from ``end``.

    Returns
    -------
    episodes : one row per mainline story (ranked by hit count)
    phases : 启动/震荡/拉升/结束 for each story, driven by that sector's equity
    """
    params = params or MainlineParams()
    empty_e = pd.DataFrame(columns=[
        "故事ID", "板块", "开始", "结束", "天数", "上榜次数", "区间涨跌幅%", "峰值日",
    ])
    empty_p = pd.DataFrame(columns=[
        "故事ID", "板块", "阶段", "开始", "结束", "天数",
        "阶段主线", "主线上榜次数", "主线阶段涨幅%", "主线最好名次", "段内涨跌幅%",
    ])

    end_ts = pd.Timestamp(end) if end is not None else None
    if start is not None and end_ts is not None:
        start_ts = pd.Timestamp(start)
        if start_ts > end_ts:
            start_ts, end_ts = end_ts, start_ts
        all_d = sorted(pd.to_datetime(pct["date"]).dropna().unique())
        dts = [pd.Timestamp(d) for d in all_d if start_ts <= pd.Timestamp(d) <= end_ts]
    else:
        if lookback is None:
            lookback = 20
        dts = window_dates(pct, int(lookback), end_ts)
    if len(dts) < max(3, params.min_phase_days):
        return empty_e, empty_p

    pv = pivot_pct(pct, dts)
    if pv.empty or pv.shape[1] == 0:
        return empty_e, empty_p
    dates = list(pv.columns)
    ranks = pv.rank(axis=0, ascending=False, method="min")
    in_top_mat = ranks <= params.hit_n
    hit_counts = in_top_mat.sum(axis=1).astype(int)
    period_cum = ((1.0 + pv.fillna(0.0) / 100.0).prod(axis=1) - 1.0) * 100.0
    n_days = len(dates)
    min_hits = max(2 if n_days < 5 else 3, int(np.ceil(params.min_hit_rate * n_days)))
    board = pd.DataFrame({"上榜次数": hit_counts, "区间涨跌幅%": period_cum})
    board = board[board["上榜次数"] >= min_hits]
    if board.empty:
        return empty_e, empty_p
    # 主线排序：上榜次数优先，涨幅仅作并列决胜
    board = board.sort_values(["上榜次数", "区间涨跌幅%"], ascending=[False, False])
    top1_hits = float(board.iloc[0]["上榜次数"])
    # 未接近榜首次数的板块，不算主线（例如偶发 3 次 vs 榜首 11 次）
    board = board[board["上榜次数"] >= max(min_hits, params.min_vs_leader * top1_hits)]
    if board.empty:
        return empty_e, empty_p
    top = board.head(int(params.max_episodes))

    ep_rows: list[dict] = []
    ph_rows: list[dict] = []
    # E1 = 出现次数最多，保持按次数名次编号（不再按时间重排故事 ID）
    for i, (sector, row) in enumerate(top.iterrows(), 1):
        sector_s = str(sector)
        eid = f"E{i}"
        hit_s = in_top_mat.loc[sector].astype(bool)
        hit_idx = [j for j, d in enumerate(dates) if bool(hit_s.loc[d])]
        # 故事跨度：首次上榜 → 周期末日（便于用净值路径切出结束段）
        a = hit_idx[0] if hit_idx else 0
        b = len(dates) - 1
        ds = dates[a : b + 1]
        sub = pv.loc[sector, ds]
        cum = float(((1.0 + sub.fillna(0.0) / 100.0).prod() - 1.0) * 100.0)
        eq = _equity_curve(sub)
        peak_day = str(eq.idxmax()) if len(eq) else ds[-1]
        hits_n = int(row["上榜次数"])
        ep_rows.append({
            "故事ID": eid,
            "板块": sector_s,
            "开始": ds[0],
            "结束": ds[-1],
            "天数": len(ds),
            "上榜次数": hits_n,
            "区间涨跌幅%": round(cum, 2),
            "峰值日": peak_day,
        })
        phases = _split_phases(
            ds,
            pv.loc[sector],
            in_top_mat.loc[sector].astype(bool),
            params,
        )
        for p in phases:
            pdates = p.get("_dates") or []
            # 阶段归属该主线本身：用其涨跌幅切阶段，不再另找「阶段主线」
            if pdates:
                sub_ph = pv.loc[sector, pdates]
                ranks_ph = ranks.loc[sector, pdates]
                in_ph = in_top_mat.loc[sector, pdates]
                hits_ph = int(in_ph.sum())
                lead_cum = float(((1.0 + sub_ph.fillna(0.0) / 100.0).prod() - 1.0) * 100.0)
                best = int(ranks_ph.min()) if ranks_ph.notna().any() else None
                seg_cum = lead_cum
            else:
                hits_ph, lead_cum, best, seg_cum = 0, 0.0, None, 0.0
            ph_rows.append({
                "故事ID": eid,
                "板块": sector_s,
                "阶段": p["阶段"],
                "开始": p["开始"],
                "结束": p["结束"],
                "天数": p["天数"],
                "阶段主线": sector_s,
                "主线上榜次数": hits_ph,
                "主线阶段涨幅%": round(lead_cum, 2),
                "主线最好名次": best,
                "段内涨跌幅%": round(seg_cum, 2),
            })

    episodes = pd.DataFrame(ep_rows)
    phases = pd.DataFrame(ph_rows)
    if not phases.empty:
        phases["阶段"] = pd.Categorical(phases["阶段"], categories=list(PHASE_ORDER), ordered=True)
        phases = phases.sort_values(["故事ID", "开始", "阶段"]).reset_index(drop=True)
        phases["阶段"] = phases["阶段"].astype(str)
    return episodes, phases


_STAGE_SHORT = {"启动": "启", "震荡": "震", "拉升": "升", "结束": "结"}


def _phase_on_date(phases: pd.DataFrame, eid: str, day: str) -> str | None:
    if phases.empty:
        return None
    ph = phases[phases["故事ID"] == eid]
    hit = ph[(ph["开始"] <= day) & (ph["结束"] >= day)]
    if hit.empty:
        return None
    return str(hit.iloc[0]["阶段"])


def per_mainline_phase_briefs(
    episodes: pd.DataFrame,
    phases: pd.DataFrame,
    asof: str | pd.Timestamp | None = None,
) -> list[dict]:
    """Compact one-liner per mainline story."""
    if episodes.empty:
        return []
    asof_s = pd.Timestamp(asof).strftime("%Y-%m-%d") if asof is not None else None
    eps = episodes.copy()
    if "故事ID" in eps.columns:
        eps["_ord"] = eps["故事ID"].astype(str).str.extract(r"(\d+)", expand=False).astype(float)
        sort_cols = ["_ord"] + (["上榜次数"] if "上榜次数" in eps.columns else [])
        eps = eps.sort_values(sort_cols, ascending=[True] + [False] * (len(sort_cols) - 1))
    briefs: list[dict] = []
    for _, ep in eps.iterrows():
        eid = str(ep["故事ID"])
        sector = str(ep["板块"])
        hits = int(ep["上榜次数"]) if "上榜次数" in ep.index and pd.notna(ep["上榜次数"]) else None
        ph = phases[phases["故事ID"] == eid].copy() if not phases.empty else pd.DataFrame()
        if not ph.empty:
            ph = ph.sort_values("开始")
        chain = "→".join(_STAGE_SHORT.get(str(p["阶段"]), str(p["阶段"])) for _, p in ph.iterrows()) or "—"
        cur_stage = "—"
        if asof_s:
            cur = _phase_on_date(phases, eid, asof_s)
            if cur:
                cur_stage = cur
            elif str(ep["结束"]) < asof_s:
                cur_stage = "已结束"
            elif str(ep["开始"]) > asof_s:
                cur_stage = "未开始"
        hit_txt = f"{hits}次/" if hits is not None else ""
        plain = f"{eid}{sector} {hit_txt}{float(ep['区间涨跌幅%']):+.1f}% ·现{cur_stage} ·{chain}"
        md = f"**{eid} {sector}** {hit_txt}{float(ep['区间涨跌幅%']):+.1f}% ·现**{cur_stage}** ·{chain}"
        briefs.append({
            "故事ID": eid,
            "板块": sector,
            "阶段": cur_stage,
            "上榜次数": hits,
            "区间涨跌幅%": float(ep["区间涨跌幅%"]),
            "text_md": md,
            "text_plain": plain,
        })
    return briefs


def daily_mainline_summaries(
    episodes: pd.DataFrame,
    phases: pd.DataFrame,
    dates: list[str] | list[pd.Timestamp] | None = None,
    max_names: int = 2,
) -> pd.DataFrame:
    """逐日主线摘要：每个交易日一行（日期, 摘要）。

    摘要优先写上榜最多的主线（E1），另附最多 max_names-1 条次主线，格式如「银行·升；保险·震」。
    """
    if episodes.empty:
        return pd.DataFrame(columns=["日期", "摘要", "主线", "阶段"])

    eps = episodes.copy()
    if "故事ID" in eps.columns:
        eps["_ord"] = eps["故事ID"].astype(str).str.extract(r"(\d+)", expand=False).astype(float)
        eps = eps.sort_values("_ord")

    if dates is None:
        # 无显式日历时：用各阶段起止之间按日填充（含周末占位，调用方宜传入交易日）
        d0 = pd.Timestamp(min(str(x) for x in eps["开始"]))
        d1 = pd.Timestamp(max(str(x) for x in eps["结束"]))
        dates = list(pd.date_range(d0, d1, freq="D"))
    day_list = [pd.Timestamp(d).strftime("%Y-%m-%d") for d in dates]

    rows: list[dict] = []
    for day in day_list:
        bits: list[str] = []
        primary_name, primary_stage = "", "—"
        for _, ep in eps.iterrows():
            if not (str(ep["开始"]) <= day <= str(ep["结束"])):
                continue
            stage = _phase_on_date(phases, str(ep["故事ID"]), day) or "—"
            name = str(ep["板块"])
            short = _STAGE_SHORT.get(stage, stage)
            bits.append(f"{name}·{short}")
            if not primary_name:
                primary_name, primary_stage = name, stage
            if len(bits) >= max_names:
                break
        summary = "；".join(bits) if bits else "—"
        rows.append({
            "日期": day,
            "摘要": summary,
            "主线": primary_name or "—",
            "阶段": primary_stage,
        })
    return pd.DataFrame(rows)


def daily_summary_grid(
    daily: pd.DataFrame,
) -> dict[str, str]:
    """{date: summary} for ranking table cells."""
    if daily is None or daily.empty:
        return {}
    return {str(r["日期"]): str(r["摘要"]) for _, r in daily.iterrows()}


def summarize_at_date(
    episodes: pd.DataFrame,
    phases: pd.DataFrame,
    asof: str | pd.Timestamp,
    dates: list[str] | list[pd.Timestamp] | None = None,
) -> dict:
    """Compact briefing + daily log hook for the strip under the ranking table."""
    asof_s = pd.Timestamp(asof).strftime("%Y-%m-%d")
    empty = {
        "asof": asof_s, "active": False,
        "text": "当前回看窗口内未识别到主线故事段。",
        "briefs": [], "daily": pd.DataFrame(columns=["日期", "摘要", "主线", "阶段"]),
    }
    if episodes.empty:
        return empty

    briefs = per_mainline_phase_briefs(episodes, phases, asof_s)
    daily = daily_mainline_summaries(episodes, phases, dates=dates)
    cover = episodes[(episodes["开始"] <= asof_s) & (episodes["结束"] >= asof_s)]
    today = daily[daily["日期"] == asof_s]
    today_txt = str(today.iloc[0]["摘要"]) if not today.empty else "—"
    lines = [
        f"**{asof_s}** {today_txt}",
        " · ".join(b["text_plain"] for b in briefs),
    ]
    out: dict = {
        "asof": asof_s,
        "active": not cover.empty,
        "text": "\n".join(lines),
        "briefs": briefs,
        "daily": daily,
    }
    if briefs:
        top = briefs[0]
        out.update({
            "故事ID": top["故事ID"],
            "板块": top["板块"],
            "阶段": top["阶段"],
            "区间涨跌幅%": top["区间涨跌幅%"],
        })
    return out
