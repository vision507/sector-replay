"""板块复盘 — 同花顺行业/概念指数日涨跌幅排名热力图.  Run: streamlit run app.py"""
from __future__ import annotations

import hashlib

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from src import store
from src.analytics import (add_pct_change, board_to_ret_grid, board_to_roll_grid,
                           load_ocr_sample, missing_trading_days, pivot_pct, rank_grid,
                           rank_table, rolling_hit_leaderboard, rolling_return_leaderboard, sector_breadth_by_date,
                           sector_screen_table, topn_frequency, window_dates)
from src.chart import candle_figure, ohlc_candles, rebase_ohlc_to_pct, sector_candles
from src.config import DATASETS
from src.mainline import MainlineParams, daily_mainline_leaders, detect_mainline_episodes, summarize_at_date
from src.market import index_daily
from src.render import DOWN_GREEN, GRID_CSS, UP_RED, members_board_html, ranking_html, sectors_board_html
from src.stocks import (
    NEAR_RET_WINDOWS,
    PRIOR_DOWN_WINDOWS,
    PRIOR_MEDIAN_WINDOWS,
    PRIOR_RET_WINDOWS,
    RANK_AGG_MODES,
    _sector_index_daily_pct,
    members_path,
    normalize_near_ret_windows,
    normalize_prior_ret_windows,
    sector_stock_bars,
    sector_stock_table,
    stock_bars_path,
    stock_quotes_path,
)
from src.trade_calendar import trading_days
from src.ui_prefs import DEFAULT_PREFS, load_prefs, save_prefs

ROLL_WINDOWS = (3, 5, 10, 20)
MAINLINE_LOOKBACKS = (20, 60, 120, 250)  # 20 ≈ 1 个月交易日

st.set_page_config(page_title="板块复盘", page_icon="📊", layout="wide")
st.html("<style>.block-container{padding:3rem 1.2rem 2rem;max-width:100%}"
        ".kpi{display:flex;justify-content:space-between;text-align:center;font-size:12px;color:#666}"
        ".kpi b{display:block;font-size:20px;color:#222}</style>")


def _seed_ui_prefs() -> dict:
    """Load saved prefs once per session and seed widget keys."""
    if "_ui_prefs" not in st.session_state:
        # 原样加载本地设置，不再用「默认更大」覆盖用户已保存的 K 线尺寸
        st.session_state["_ui_prefs"] = load_prefs()
    return st.session_state["_ui_prefs"]


def _apply_pref_keys(dataset: str, prefs: dict) -> None:
    """Map logical prefs → Streamlit widget keys (only if key missing)."""
    mapping = {
        "lookback": "lookback",
        "top_pick": "top_pick",
        "board": "board",
        "roll_show_n": f"roll_show_n_{dataset}",
        "ret_window": f"ret_window_{dataset}",
        "strength_window": f"strength_window_{dataset}",
        "extra_ret_on": f"extra_ret_on_{dataset}",
        "extra_ret_window": f"extra_ret_win_v2_{dataset}",
        "extra_ret_show_n": f"extra_ret_n_v2_{dataset}",
        "extra_ret_more": f"extra_ret_more_v2_{dataset}",
        "extra_str_on": f"extra_str_on_{dataset}",
        "extra_str_window": f"extra_str_win_{dataset}",
        "extra_str_show_n": f"extra_str_n_{dataset}",
        "extra_str_more": f"extra_str_more_{dataset}",
        "mainline_on": f"mainline_on_{dataset}",
        "mainline_show_n": f"mainline_show_n_{dataset}",
        "mainline_hit_n": f"mainline_hit_n_{dataset}",
        "scheme": "scheme",
        "newest_left": "newest_left",
        "cap": "cap",
        "color_pivot": "color_pivot",
        "chart_pos": "chart_pos",
        "chart_w": "chart_w",
        "chart_h": "chart_h",
        "chart_bars": "chart_bars",
        "candle_span": "candle_span",
        "mb_n": f"mb_n_{dataset}",
        "mb_font": f"mb_font_{dataset}",
        "mb_regime": f"mb_regime_{dataset}",
        "mb_zoom": f"mb_zoom_{dataset}",
        "mb_chart_w": f"mb_chart_w_{dataset}",
        "mb_show_place": f"mb_show_place_{dataset}",
        "mb_rank_agg": f"mb_rank_agg_{dataset}",
        "mb_dn_custom": f"mb_dn_custom_{dataset}",
        "mb_ret_custom": f"mb_ret_custom_{dataset}",
        "mb_prior_ret": f"mb_prior_ret_{dataset}",
        "mb_prior_dn": f"mb_prior_dn_{dataset}",
        "mb_prior_med": f"mb_prior_med_{dataset}",
        "mb_near_ret": f"mb_near_ret_{dataset}",
    }
    for pref_key, sess_key in mapping.items():
        if sess_key not in st.session_state and pref_key in prefs:
            st.session_state[sess_key] = prefs[pref_key]
    # 列顺序全局共享（不按 dataset 分），须在 _collect_and_save_prefs 前种好
    if "mb_col_order" not in st.session_state:
        st.session_state["mb_col_order"] = list(prefs.get("mb_col_order") or [])


def _collect_and_save_prefs(dataset: str) -> None:
    """Persist current sidebar widget values for next launch."""
    prefs = {
        "lookback": st.session_state.get("lookback", DEFAULT_PREFS["lookback"]),
        "top_pick": st.session_state.get("top_pick", DEFAULT_PREFS["top_pick"]),
        "board": st.session_state.get("board", DEFAULT_PREFS["board"]),
        "roll_show_n": st.session_state.get(f"roll_show_n_{dataset}", DEFAULT_PREFS["roll_show_n"]),
        "ret_window": st.session_state.get(f"ret_window_{dataset}", DEFAULT_PREFS["ret_window"]),
        "strength_window": st.session_state.get(f"strength_window_{dataset}", DEFAULT_PREFS["strength_window"]),
        "extra_ret_on": bool(st.session_state.get(f"extra_ret_on_{dataset}", DEFAULT_PREFS["extra_ret_on"])),
        "extra_ret_window": st.session_state.get(f"extra_ret_win_v2_{dataset}", DEFAULT_PREFS["extra_ret_window"]),
        "extra_ret_show_n": st.session_state.get(f"extra_ret_n_v2_{dataset}", DEFAULT_PREFS["extra_ret_show_n"]),
        "extra_ret_more": list(st.session_state.get(f"extra_ret_more_v2_{dataset}", DEFAULT_PREFS["extra_ret_more"])),
        "extra_str_on": bool(st.session_state.get(f"extra_str_on_{dataset}", DEFAULT_PREFS["extra_str_on"])),
        "extra_str_window": st.session_state.get(f"extra_str_win_{dataset}", DEFAULT_PREFS["extra_str_window"]),
        "extra_str_show_n": st.session_state.get(f"extra_str_n_{dataset}", DEFAULT_PREFS["extra_str_show_n"]),
        "extra_str_more": list(st.session_state.get(f"extra_str_more_{dataset}", DEFAULT_PREFS["extra_str_more"])),
        "mainline_on": bool(st.session_state.get(f"mainline_on_{dataset}", False)),
        "mainline_show_n": st.session_state.get(f"mainline_show_n_{dataset}", DEFAULT_PREFS["mainline_show_n"]),
        "mainline_hit_n": st.session_state.get(f"mainline_hit_n_{dataset}", DEFAULT_PREFS["mainline_hit_n"]),
        "scheme": st.session_state.get("scheme", DEFAULT_PREFS["scheme"]),
        "newest_left": bool(st.session_state.get("newest_left", True)),
        "cap": float(st.session_state.get("cap", DEFAULT_PREFS["cap"])),
        "color_pivot": bool(st.session_state.get("color_pivot", False)),
        "chart_pos": st.session_state.get("chart_pos", DEFAULT_PREFS["chart_pos"]),
        "chart_w": int(st.session_state.get("chart_w", DEFAULT_PREFS["chart_w"])),
        "chart_h": int(st.session_state.get("chart_h", DEFAULT_PREFS["chart_h"])),
        "chart_bars": int(st.session_state.get("chart_bars", DEFAULT_PREFS["chart_bars"])),
        "candle_span": int(st.session_state.get("candle_span", DEFAULT_PREFS["candle_span"])),
        "mb_n": st.session_state.get(f"mb_n_{dataset}", DEFAULT_PREFS["mb_n"]),
        "mb_font": int(st.session_state.get(f"mb_font_{dataset}", DEFAULT_PREFS["mb_font"])),
        "mb_regime": int(st.session_state.get(f"mb_regime_{dataset}", DEFAULT_PREFS["mb_regime"])),
        "mb_zoom": float(st.session_state.get(f"mb_zoom_{dataset}", DEFAULT_PREFS["mb_zoom"])),
        "mb_chart_w": int(st.session_state.get(f"mb_chart_w_{dataset}", DEFAULT_PREFS["mb_chart_w"])),
        "mb_show_place": bool(st.session_state.get(
            f"mb_show_place_{dataset}", DEFAULT_PREFS["mb_show_place"],
        )),
        "mb_rank_agg": st.session_state.get(
            f"mb_rank_agg_{dataset}", DEFAULT_PREFS["mb_rank_agg"],
        ),
        "mb_dn_custom": int(st.session_state.get(
            f"mb_dn_custom_{dataset}", DEFAULT_PREFS["mb_dn_custom"],
        )),
        "mb_ret_custom": int(st.session_state.get(
            f"mb_ret_custom_{dataset}", DEFAULT_PREFS["mb_ret_custom"],
        )),
        "mb_prior_ret": list(st.session_state.get(
            f"mb_prior_ret_{dataset}", DEFAULT_PREFS["mb_prior_ret"],
        ) or []),
        "mb_prior_dn": list(st.session_state.get(
            f"mb_prior_dn_{dataset}", DEFAULT_PREFS["mb_prior_dn"],
        ) or []),
        "mb_prior_med": list(st.session_state.get(
            f"mb_prior_med_{dataset}", DEFAULT_PREFS["mb_prior_med"],
        ) or []),
        "mb_near_ret": list(st.session_state.get(
            f"mb_near_ret_{dataset}", DEFAULT_PREFS["mb_near_ret"],
        ) or []),
        "mb_col_order": list(st.session_state.get(
            "mb_col_order", DEFAULT_PREFS["mb_col_order"],
        ) or []),
    }
    prev = st.session_state.get("_ui_prefs") or {}
    if prefs != prev:
        save_prefs(prefs)
        st.session_state["_ui_prefs"] = prefs


def _mtime(dataset: str) -> float:
    for p in (store.bars_path(dataset), store.demo_path(dataset)):
        if p.exists():
            return p.stat().st_mtime
    return 0.0


@st.cache_data(show_spinner=False, ttl=6 * 3600)
def get_calendar() -> pd.DatetimeIndex:
    return trading_days()


@st.cache_data(show_spinner=False)
def cached_mainlines(
    dataset: str,
    _mtime_key: float,
    end: str,
    lookback: int,
    hit_n: int,
    start: str = "",
) -> tuple[pd.DataFrame, pd.DataFrame]:
    pct, _ = load_pct(dataset, _mtime_key)
    return detect_mainline_episodes(
        pct,
        end=pd.Timestamp(end) if end else None,
        lookback=int(lookback),
        start=pd.Timestamp(start) if start else None,
        params=MainlineParams(hit_n=int(hit_n)),
    )


@st.cache_data(show_spinner=False, ttl=120)
def _fetch_index_ohlc(symbol: str, _day_key: str) -> pd.DataFrame:
    """Cached fetch; ``_day_key`` busts cache across calendar days."""
    return index_daily(symbol)


def get_index_ohlc(symbol: str) -> pd.DataFrame:
    """指数日 K；空结果不长期占用缓存，便于重试。"""
    day = pd.Timestamp.today().strftime("%Y-%m-%d")
    try:
        df = _fetch_index_ohlc(symbol, day)
    except Exception:  # noqa: BLE001
        return pd.DataFrame()
    if df is None or df.empty:
        try:
            _fetch_index_ohlc.clear()
            df = _fetch_index_ohlc(symbol, day)
        except Exception:  # noqa: BLE001
            return pd.DataFrame()
    return df if df is not None else pd.DataFrame()


@st.cache_data(show_spinner=False)
def load_pct(dataset: str, _mtime_key: float) -> tuple[pd.DataFrame, str]:
    if DATASETS[dataset].provider == "ocr":
        return load_ocr_sample(), "ocr"
    bars, origin = store.load_bars(dataset)
    if bars.empty:
        return bars.assign(pct_change=pd.Series(dtype=float)), "empty"
    return add_pct_change(bars), origin


@st.cache_data(show_spinner="计算成分股排名…", ttl=300)
def get_sector_stocks(
    dataset: str,
    sector_name: str,
    sector_code: str,
    _bust: float,
    regime_lookback: int = 10,
    rank_agg: str = "平均",
    down_custom: int = 30,
    ret_custom: int = 20,
    ensure: bool = False,
    force_bar_days: int = 1,
    near_ret_windows: tuple[int, ...] | list[int] | str = NEAR_RET_WINDOWS,
    prior_ret_windows: tuple[int, ...] | list[int] | str = PRIOR_RET_WINDOWS,
) -> pd.DataFrame:
    """成分股快照表。默认只用本地缓存计算；ensure=True 时才补名单/缺日K。"""
    near_wins = normalize_near_ret_windows(near_ret_windows)
    prior_wins = normalize_prior_ret_windows(prior_ret_windows)
    kwargs = dict(
        dataset=dataset,
        sector_name=sector_name,
        sector_code=sector_code,
        refresh_quotes=bool(ensure),
        ensure=bool(ensure),
        regime_lookback=int(regime_lookback or 10),
        rank_agg=str(rank_agg or "平均"),
        down_custom=int(down_custom or 30),
        ret_custom=int(ret_custom or 20),
        force_bar_days=int(force_bar_days or 1),
        near_ret_windows=near_wins,
        prior_ret_windows=prior_wins,
    )
    try:
        return sector_stock_table(**kwargs)
    except TypeError:
        # 热重载偶发旧签名：去掉新参数再试
        kwargs.pop("force_bar_days", None)
        kwargs.pop("near_ret_windows", None)
        kwargs.pop("prior_ret_windows", None)
        return sector_stock_table(**kwargs)


@st.cache_data(show_spinner="正在准备成分股日涨跌…", ttl=120)
def get_sector_stock_pct(
    dataset: str,
    sector_name: str,
    sector_code: str,
    _bust: float,
    ensure: bool = False,
) -> pd.DataFrame:
    """成分股日涨跌幅长表（K线用）。默认不重复 ensure（榜单已补过）。"""
    return sector_stock_bars(
        dataset, sector_name, sector_code=sector_code, ensure=bool(ensure),
    )


@st.cache_data(show_spinner=False, ttl=120)
def cached_sector_screen(
    dataset: str,
    _mtime_key: float,
    end: str,
) -> pd.DataFrame:
    """全板块前3日综合筛选表（纯本地指数涨跌，无成分重算）。"""
    pct_df, _ = load_pct(dataset, _mtime_key)
    end_ts = pd.Timestamp(end) if end else None
    return sector_screen_table(pct_df, end=end_ts, lookback=120)


def _sector_code_by_name(dataset: str, sector_name: str, pct: pd.DataFrame) -> str:
    """从 sectors.csv 或 bars 反查同花顺板块代码。"""
    sp = store.sectors_path(dataset)
    if sp.exists():
        try:
            sec = pd.read_csv(sp, dtype={"code": str, "name": str})
            hit = sec.loc[sec["name"] == sector_name, "code"]
            if not hit.empty:
                return str(hit.iloc[0])
        except Exception:  # noqa: BLE001
            pass
    if not pct.empty and "name" in pct.columns and "code" in pct.columns:
        hit = pct.loc[pct["name"] == sector_name, "code"]
        if not hit.empty:
            return str(hit.iloc[0])
    return ""


@st.cache_data(show_spinner=False)
def cached_grid_html(
    dataset: str,
    _mtime_key: float,
    lookback: int,
    end: str,
    top_n: int,
    ascending: bool,
    cap: float,
    red_up: bool,
    newest_left: bool,
    gaps_key: tuple[tuple[str, str], ...],
    roll_show_n: int,
    ret_window: int,
    strength_window: int,
    hit_top_n: int,
    mainline_on: bool,
    mainline_lookback: int,
    mainline_hit_n: int,
    mainline_show_n: int,
    mainline_label_extra: str = "",
    mainline_range_start: str = "",
    mainline_range_end: str = "",
    extra_ret_specs: tuple[tuple[int, int], ...] = (),
    extra_str_specs: tuple[tuple[int, int], ...] = (),
) -> str:
    """Daily ranks + mainline strip + return/strength strips + Shanghai/breadth.

    ``extra_ret_specs`` / ``extra_str_specs``: optional extra bands as ``((window, list_n), ...)``.
    """
    pct, _ = load_pct(dataset, _mtime_key)
    end_ts = pd.Timestamp(end) if end else None
    dates = window_dates(pct, lookback, end_ts)
    pv = pivot_pct(pct, dates)
    grid = rank_grid(pv, top_n, ascending=ascending)
    gaps = dict(gaps_key)
    show_dates = [pd.Timestamp(d).strftime("%Y-%m-%d") for d in dates]

    extra_wins = [int(w) for w, _ in extra_ret_specs] + [int(w) for w, _ in extra_str_specs]
    # Extra history so early visible columns still have full rolling windows.
    need = lookback + max(
        ret_window, strength_window,
        mainline_lookback if mainline_on else 1,
        *(extra_wins or [1]),
        *ROLL_WINDOWS,
    ) - 1
    hist_dates = window_dates(pct, need, end_ts)
    hist_pv = pivot_pct(pct, hist_dates)

    ret_board = rolling_return_leaderboard(
        hist_pv, window=ret_window, show_dates=show_dates, list_n=roll_show_n, ascending=False,
    )
    hit_board = rolling_hit_leaderboard(
        hist_pv, window=strength_window, top_n=hit_top_n, show_dates=show_dates,
        list_n=roll_show_n, ascending=False, sort_by="hits",
    )
    ret_bands = [(f"近{ret_window}日区间涨幅 · 前{roll_show_n}", board_to_ret_grid(ret_board))]
    seen_ret = {int(ret_window)}
    for win, n_show in extra_ret_specs:
        win, n_show = int(win), int(n_show)
        if win in seen_ret:
            continue
        seen_ret.add(win)
        extra_board = rolling_return_leaderboard(
            hist_pv, window=win, show_dates=show_dates, list_n=n_show, ascending=False,
        )
        ret_bands.append((f"近{win}日区间涨幅 · 前{n_show}", board_to_ret_grid(extra_board)))
    # 短周期在上，便于扫短线
    ret_bands.sort(key=lambda x: int(x[0].split("日")[0].replace("近", "")))
    roll_bands = [(
        f"近{strength_window}日强度 · 进日涨幅前{hit_top_n}次数 · 前{roll_show_n}",
        board_to_roll_grid(hit_board),
    )]
    seen_str = {int(strength_window)}
    for win, n_show in extra_str_specs:
        win, n_show = int(win), int(n_show)
        if win in seen_str:
            continue
        seen_str.add(win)
        extra_hit = rolling_hit_leaderboard(
            hist_pv, window=win, top_n=hit_top_n, show_dates=show_dates,
            list_n=n_show, ascending=False, sort_by="hits",
        )
        roll_bands.append((
            f"近{win}日强度 · 进日涨幅前{hit_top_n}次数 · 前{n_show}",
            board_to_roll_grid(extra_hit),
        ))
    roll_bands.sort(key=lambda x: int(x[0].split("日")[0].replace("近", "")))

    mainline_grid = None
    mainline_label = ""
    if mainline_on:
        mainline_grid = daily_mainline_leaders(
            hist_pv,
            window=int(mainline_lookback),
            show_dates=show_dates,
            list_n=int(mainline_show_n),
            hit_n=int(mainline_hit_n),
        )
        span_txt = mainline_label_extra or f"近{int(mainline_lookback)}日"
        mainline_label = (
            f"主线 · {span_txt}排行榜上榜最多 · 前{int(mainline_show_n)}"
            f"（次数优先，涨幅决胜）"
        )

    breadth = sector_breadth_by_date(pv)

    return ranking_html(
        grid, top_n, cap=cap, red_up=red_up, newest_left=newest_left, gaps=gaps,
        ret_bands=ret_bands, roll_bands=roll_bands,
        mainline_grid=mainline_grid, mainline_label=mainline_label,
        breadth=breadth,
        breadth_label="行业涨跌家数（同花顺一级，本表板块）",
    )


# CSS lives in the component so isolate_styles=True still styles the table.
# Click paints highlight locally first; Python only refreshes the K-line.
# HTML is cached on window.__rkHtml so selection clicks don't re-ship multi-MB tables.
GRID_JS = """
export default function(component) {
    const { data, setTriggerValue, parentElement } = component;
    const payload = (typeof data === 'string') ? {html: data, sig: 'raw'} : (data || {});
    window.__rkHtml = window.__rkHtml || {};
    if (payload.html) window.__rkHtml[payload.sig || 'default'] = payload.html;
    const html = window.__rkHtml[payload.sig || 'default'];
    let root = parentElement.querySelector('.rk-root');
    if (!root) {
        root = document.createElement('div');
        root.className = 'rk-root';
        parentElement.appendChild(root);
    }
    if (html && root.dataset.htmlSig !== payload.sig) {
        root.innerHTML = html;
        root.dataset.htmlSig = payload.sig || '';
    }
    const wrap = root.querySelector('.rk-wrap');
    if (wrap) {
        // 强制竖向铺满、禁止表内上下滚动（只保留横向）
        wrap.style.maxHeight = 'none';
        wrap.style.height = 'auto';
        wrap.style.overflowY = 'hidden';
        wrap.style.overflowX = 'auto';
        const saved = window.__rkScroll;
        if (saved && !wrap.dataset.scrollRestored) {
            wrap.scrollLeft = saved[1] || 0;
            wrap.dataset.scrollRestored = '1';
        }
        wrap.onscroll = () => { window.__rkScroll = [0, wrap.scrollLeft]; };
    }
    // 拨开 Streamlit 组件外壳可能带来的高度/滚动限制
    let el = root;
    for (let i = 0; i < 6 && el; i++) {
        el.style.maxHeight = 'none';
        el.style.height = 'auto';
        if (el !== wrap) el.style.overflowY = 'visible';
        el = el.parentElement;
    }
    const paint = (name, date) => {
        root.querySelectorAll('td.hl, td.mk, th.mk').forEach((el) => el.classList.remove('hl', 'mk'));
        if (name) root.querySelectorAll('td[data-n="' + CSS.escape(name) + '"]').forEach((el) => el.classList.add('hl'));
        if (date) {
            root.querySelectorAll('th[data-d="' + date + '"]').forEach((el) => el.classList.add('mk'));
            if (name) {
                const cell = root.querySelector('td[data-n="' + CSS.escape(name) + '"][data-d="' + date + '"]');
                if (cell) cell.classList.add('mk');
            }
        }
    };
    paint(payload.highlight || '', payload.markDate || '');
    if (!root.dataset.bound) {
        root.dataset.bound = '1';
        root.addEventListener('click', (e) => {
            const td = e.target.closest('td');
            if (!td || td.classList.contains('rn') || !td.dataset.n) return;
            const name = td.dataset.n;
            const date = td.dataset.d || '';
            paint(name, date);  // instant feedback — don't wait for the Python round-trip
            setTriggerValue('pick', {name, date});
        });
    }
}
"""
rank_grid_component = st.components.v2.component(
    "sector_rank_grid",
    css=GRID_CSS + "\n/* v-noscroll */",
    js=GRID_JS,
)
# 成分股热力表：独立组件实例，避免与板块表抢 HTML/滚动缓存
stock_rank_grid_component = st.components.v2.component(
    "stock_rank_grid",
    css=GRID_CSS + "\n/* v-noscroll */",
    js=GRID_JS.replace("window.__rkHtml", "window.__stkHtml")
    .replace("window.__rkScroll", "window.__stkScroll")
    .replace(".rk-root", ".stk-root")
    .replace("'rk-root'", "'stk-root'"),
)

# 成分股榜单：表头点击排序 + 拖拽调列宽 + 拖拽调列序
MEMBERS_BOARD_JS = """
export default function(component) {
    const { data, setTriggerValue, parentElement } = component;
    const payload = (typeof data === 'string') ? {html: data} : (data || {});
    let root = parentElement.querySelector('.mb-root');
    if (!root) {
        root = document.createElement('div');
        root.className = 'mb-root';
        parentElement.appendChild(root);
    }

    const PINNED = new Set(['#', '代码', '名称']);
    const DEFAULT_W = {
        '#': 26, '代码': 52, '名称': 64, '当日涨跌幅%': 92, '昨日涨跌幅%': 92,
        '市盈率': 44, '换手率%': 44, '量比': 38,
        '前2日涨跌幅%': 86, '前3日涨跌幅%': 86, '前5日涨跌幅%': 86, '前10日涨跌幅%': 90, '前20日涨跌幅%': 90,
        '近2日涨跌幅%': 86, '近3日涨跌幅%': 86, '近5日涨跌幅%': 86, '近10日涨跌幅%': 90, '近20日涨跌幅%': 90,
        '3日均排名': 72, '5日均排名': 72, '10日均排名': 76, '20日均排名': 76,
        '30日均排名': 76, '60日均排名': 76, '100日均排名': 82,
        '涨日均排名': 86, '跌日均排名': 86,
        '跌5日均排名': 86, '跌10日均排名': 90, '跌20日均排名': 90, '跌自定均排名': 96,
        '前3日中位': 72, '前5日中位': 72, '前10日中位': 76, '前30日中位': 76, '前100日中位': 82,
        '前3日涨幅得分': 90, '前日涨跌幅得分': 90, '前3日综合分': 86, '前3日综合2': 86,
        '5日板块相似%': 86, '10日板块相似%': 90, '100日板块相似%': 96, '板块相似%': 78,
        '前3日跌中位': 86, '前5日跌中位': 86, '前10日跌中位': 90, '前30日跌中位': 90, '前100日跌中位': 96,
        '前3日跌中幅': 86, '前5日跌中幅': 86, '前10日跌中幅': 90, '前30日跌中幅': 90, '前100日跌中幅': 96,
    };

    const colKey = (th, i) => th.dataset.col || (i === 0 ? '#' : '');
    const getKeys = (table) => Array.from(table.querySelectorAll('thead th')).map((th, i) => colKey(th, i));
    const isPinned = (k) => PINNED.has(k);

    const moveColumn = (table, fromIdx, toIdx) => {
        if (fromIdx === toIdx || fromIdx < 0 || toIdx < 0) return;
        const rows = [table.querySelector('thead tr'), ...table.querySelectorAll('tbody tr')].filter(Boolean);
        rows.forEach((row) => {
            const cells = Array.from(row.children);
            if (fromIdx >= cells.length || toIdx >= cells.length) return;
            const [cell] = cells.splice(fromIdx, 1);
            cells.splice(toIdx, 0, cell);
            cells.forEach((c) => row.appendChild(c));
        });
    };

    const applyColOrder = (table, order) => {
        if (!table || !order || !order.length) return;
        const keys = getKeys(table);
        const pinned = keys.filter((k) => isPinned(k));
        const movable = keys.filter((k) => !isPinned(k));
        const wanted = [];
        order.forEach((k) => { if (movable.includes(k) && !wanted.includes(k)) wanted.push(k); });
        movable.forEach((k) => { if (!wanted.includes(k)) wanted.push(k); });
        const target = pinned.concat(wanted);
        for (let i = 0; i < target.length; i++) {
            const cur = getKeys(table);
            const j = cur.indexOf(target[i]);
            if (j >= 0 && j !== i) moveColumn(table, j, i);
        }
    };

    const emitOrder = (table) => {
        const order = getKeys(table).filter((k) => k && !isPinned(k));
        window.__mbColOrder = order;
        setTriggerValue('col_order', {order});
    };

    const applyWidths = () => {
        const table = root.querySelector('table.mb');
        if (!table) return;
        if (window.__mbColWVer !== 28) {
            window.__mbColW = {};
            window.__mbColWVer = 28;
        }
        const saved = window.__mbColW || {};
        const ths = Array.from(table.querySelectorAll('thead th'));
        table.style.width = 'max-content';
        ths.forEach((th, i) => {
            const key = colKey(th, i);
            const w = saved[key] || DEFAULT_W[key] || Math.max(36, Math.min(72, th.scrollWidth + 2));
            th.style.width = w + 'px';
            th.style.minWidth = w + 'px';
            th.style.maxWidth = w + 'px';
            table.querySelectorAll('tbody tr').forEach((tr) => {
                const td = tr.children[i];
                if (td) {
                    td.style.width = w + 'px';
                    td.style.minWidth = w + 'px';
                    td.style.maxWidth = w + 'px';
                }
            });
        });
    };

    const installGrips = () => {
        const table = root.querySelector('table.mb');
        if (!table) return;
        table.querySelectorAll('thead th').forEach((th, idx) => {
            if (th.querySelector('.grip')) return;
            th.style.position = 'sticky';
            const grip = document.createElement('span');
            grip.className = 'grip';
            grip.title = '拖拽调整列宽';
            th.appendChild(grip);
            grip.addEventListener('mousedown', (e) => {
                e.preventDefault();
                e.stopPropagation();
                grip.classList.add('dragging');
                const startX = e.clientX;
                const startW = th.getBoundingClientRect().width;
                const key = colKey(th, idx);
                const onMove = (ev) => {
                    const nw = Math.max(36, Math.round(startW + (ev.clientX - startX)));
                    window.__mbColW = window.__mbColW || {};
                    window.__mbColW[key] = nw;
                    applyWidths();
                };
                const onUp = () => {
                    grip.classList.remove('dragging');
                    document.removeEventListener('mousemove', onMove);
                    document.removeEventListener('mouseup', onUp);
                    applyWidths();
                };
                document.addEventListener('mousemove', onMove);
                document.addEventListener('mouseup', onUp);
            });
        });
    };

    const installColDrag = () => {
        const table = root.querySelector('table.mb');
        if (!table) return;
        const pinnedN = getKeys(table).filter((k) => isPinned(k)).length;
        Array.from(table.querySelectorAll('thead th')).forEach((th, idx) => {
            const key = colKey(th, idx);
            if (isPinned(key)) {
                th.removeAttribute('draggable');
                th.classList.remove('draggable-col');
                th.ondragstart = null;
                th.ondragend = null;
                th.ondragover = null;
                th.ondragleave = null;
                th.ondrop = null;
                return;
            }
            th.classList.add('draggable-col');
            th.setAttribute('draggable', 'true');
            const baseTip = (th.getAttribute('title') || '').split(' · 按住拖拽')[0];
            th.title = (baseTip ? baseTip + ' · ' : '') + '按住拖拽可调整列顺序；单击排序';
            th.ondragstart = (e) => {
                if (e.target.closest('.grip')) { e.preventDefault(); return; }
                const from = Array.from(table.querySelectorAll('thead th')).indexOf(th);
                window.__mbDragFrom = from;
                window.__mbDragMoved = false;
                th.classList.add('col-dragging');
                try { e.dataTransfer.setData('text/plain', key); e.dataTransfer.effectAllowed = 'move'; } catch (_) {}
            };
            th.ondragend = () => {
                th.classList.remove('col-dragging');
                table.querySelectorAll('thead th').forEach((x) => x.classList.remove('col-drag-over'));
                window.__mbDragFrom = null;
            };
            th.ondragover = (e) => {
                e.preventDefault();
                if (window.__mbDragFrom == null) return;
                const toKey = colKey(th, Array.from(table.querySelectorAll('thead th')).indexOf(th));
                if (isPinned(toKey)) return;
                table.querySelectorAll('thead th').forEach((x) => x.classList.remove('col-drag-over'));
                th.classList.add('col-drag-over');
                try { e.dataTransfer.dropEffect = 'move'; } catch (_) {}
            };
            th.ondragleave = () => { th.classList.remove('col-drag-over'); };
            th.ondrop = (e) => {
                e.preventDefault();
                th.classList.remove('col-drag-over');
                const from = window.__mbDragFrom;
                const thsNow = Array.from(table.querySelectorAll('thead th'));
                const to = thsNow.indexOf(th);
                if (from == null || to < 0 || from === to) return;
                if (to < pinnedN) return;
                window.__mbDragMoved = true;
                moveColumn(table, from, to);
                applyWidths();
                installColDrag();
                emitOrder(table);
            };
        });
    };

    const refreshChrome = () => {
        const table = root.querySelector('table.mb');
        if (!table) return;
        const order = payload.col_order || window.__mbColOrder || [];
        applyColOrder(table, order);
        applyWidths();
        installGrips();
        installColDrag();
    };

    if (payload.html && root.dataset.sig !== (payload.sig || '')) {
        root.innerHTML = payload.html;
        root.dataset.sig = payload.sig || '';
        const wrap = root.querySelector('.mb-scroll');
        const saved = window.__mbScroll;
        if (wrap && saved) { wrap.scrollTop = saved[0]; wrap.scrollLeft = saved[1]; }
        if (wrap) wrap.onscroll = () => { window.__mbScroll = [wrap.scrollTop, wrap.scrollLeft]; };
        refreshChrome();
    } else if (root.querySelector('table.mb')) {
        refreshChrome();
    }

    if (!root.dataset.bound) {
        root.dataset.bound = '1';
        root.addEventListener('click', (e) => {
            if (e.target.closest('.grip')) return;
            if (window.__mbDragMoved) { window.__mbDragMoved = false; return; }
            const th = e.target.closest('th[data-col]');
            if (th && th.dataset.col) {
                setTriggerValue('sort', {col: th.dataset.col});
                return;
            }
            const nameCell = e.target.closest('td.name[data-n], tr.mb-row[data-n]');
            if (nameCell && nameCell.dataset.n) {
                setTriggerValue('pick', {name: nameCell.dataset.n});
            }
        });
    }
}
"""
members_board_component = st.components.v2.component(
    "members_board",
    # 列紧凑；整表右对齐，与右侧个股K贴紧
    css=".mb-root{display:block;width:100%;max-width:100%;box-sizing:border-box;vertical-align:top}",
    js=MEMBERS_BOARD_JS,
)


def _on_members_board_event() -> None:
    state = st.session_state.get("members_board")
    if state is None:
        return
    sort_ev = getattr(state, "sort", None)
    if sort_ev is None and isinstance(state, dict):
        sort_ev = state.get("sort")
    if isinstance(sort_ev, dict) and sort_ev.get("col"):
        col = str(sort_ev["col"])
        prev = st.session_state.get("mb_sort_col")
        if prev == col:
            st.session_state["mb_sort_asc"] = not bool(st.session_state.get("mb_sort_asc", False))
        else:
            st.session_state["mb_sort_col"] = col
            # 均排名/市盈率默认升序（越小越好）；其余默认降序
            asc_default = col in {
                "3日均排名", "5日均排名", "10日均排名", "20日均排名",
                "30日均排名", "60日均排名", "100日均排名",
                "涨日均排名", "跌日均排名",
                "跌5日均排名", "跌10日均排名", "跌20日均排名", "跌自定均排名",
                "前3日中位", "前5日中位", "前10日中位", "前30日中位", "前100日中位",
                "前3日跌中位", "前5日跌中位", "前10日跌中位", "前30日跌中位", "前100日跌中位",
                "前3日综合分",
                "市盈率", "代码", "名称",
            }
            st.session_state["mb_sort_asc"] = asc_default
    order_ev = getattr(state, "col_order", None)
    if order_ev is None and isinstance(state, dict):
        order_ev = state.get("col_order")
    if isinstance(order_ev, dict) and order_ev.get("order"):
        order = [str(x) for x in (order_ev.get("order") or []) if str(x).strip()]
        if order:
            st.session_state["mb_col_order"] = order
            prefs = dict(st.session_state.get("_ui_prefs") or load_prefs())
            prefs["mb_col_order"] = order
            save_prefs(prefs)
            st.session_state["_ui_prefs"] = prefs
    pick_ev = getattr(state, "pick", None)
    if pick_ev is None and isinstance(state, dict):
        pick_ev = state.get("pick")
    if isinstance(pick_ev, dict) and pick_ev.get("name"):
        st.session_state["stock_pick"] = pick_ev["name"]
    elif isinstance(pick_ev, str) and pick_ev:
        st.session_state["stock_pick"] = pick_ev


def _on_sectors_board_event() -> None:
    """全板块筛选表：排序 / 点名称选板块 / 列序。"""
    state = st.session_state.get("sectors_board")
    if state is None:
        return
    sort_ev = getattr(state, "sort", None)
    if sort_ev is None and isinstance(state, dict):
        sort_ev = state.get("sort")
    if isinstance(sort_ev, dict) and sort_ev.get("col"):
        col = str(sort_ev["col"])
        prev = st.session_state.get("sb_sort_col")
        if prev == col:
            st.session_state["sb_sort_asc"] = not bool(st.session_state.get("sb_sort_asc", False))
        else:
            st.session_state["sb_sort_col"] = col
            asc_default = col in {
                "3日均排名", "5日均排名", "10日均排名", "20日均排名",
                "前3日中位", "前5日中位", "前10日中位", "前30日中位",
                "代码", "名称",
            }
            st.session_state["sb_sort_asc"] = asc_default
    order_ev = getattr(state, "col_order", None)
    if order_ev is None and isinstance(state, dict):
        order_ev = state.get("col_order")
    if isinstance(order_ev, dict) and order_ev.get("order"):
        order = [str(x) for x in (order_ev.get("order") or []) if str(x).strip()]
        if order:
            st.session_state["sb_col_order"] = order
    pick_ev = getattr(state, "pick", None)
    if pick_ev is None and isinstance(state, dict):
        pick_ev = state.get("pick")
    name = None
    if isinstance(pick_ev, dict) and pick_ev.get("name"):
        name = str(pick_ev["name"])
    elif isinstance(pick_ev, str) and pick_ev:
        name = pick_ev
    if name:
        prev = st.session_state.get("sector_pick")
        st.session_state["sector_pick"] = name
        st.session_state["_members_sector"] = name
        if prev != name:
            st.session_state.pop("stock_pick", None)
            st.session_state.pop("_mb_snap", None)
            st.session_state.pop("_mb_data_key", None)
            st.rerun()


def _on_grid_pick() -> None:
    picked = st.session_state["rank_grid"].pick
    if not picked:
        return
    if isinstance(picked, dict):
        name, date = picked.get("name"), picked.get("date")
    else:
        name, date = picked, None
    if name:
        prev = st.session_state.get("sector_pick")
        st.session_state["sector_pick"] = name
        st.session_state["_members_sector"] = name
        if prev != name:
            st.session_state.pop("stock_pick", None)
            # 成分股面板需整页刷新才能跟选
            st.session_state.pop("_mb_snap", None)
            st.session_state.pop("_mb_data_key", None)
            st.rerun()
    if date:
        st.session_state["mark_date"] = date


def _on_stock_grid_pick() -> None:
    picked = st.session_state.get("stock_rank_grid", {})
    picked = getattr(picked, "pick", None) or (picked.get("pick") if isinstance(picked, dict) else None)
    if not picked:
        return
    if isinstance(picked, dict):
        name, date = picked.get("name"), picked.get("date")
    else:
        name, date = picked, None
    if name:
        st.session_state["stock_pick"] = name
    if date:
        st.session_state["mark_date"] = date


ORIGIN_NOTE = {
    "cache": ("success", "实时数据（本地缓存；同花顺一级行业写入本地 parquet）"),
    "demo": ("warning", "演示数据（data/demo 快照）。点击侧栏「更新数据」下载最新行情。"),
    "ocr": ("warning", "东财截图 OCR 样例（仅每日前 15 名，非实时行情，仅供演示）"),
    "empty": ("error", "没有数据：请点击侧栏「更新数据」，或运行 python -m src.update"),
}

# ------------------------------------------------------------------ sidebar
_prefs = _seed_ui_prefs()
with st.sidebar:
    st.header("板块复盘")
    dataset = st.radio("板块分类", list(DATASETS), format_func=lambda k: DATASETS[k].label, index=0)
    _apply_pref_keys(dataset, _prefs)
    # 校验附加周期
    _ex_win_key = f"extra_ret_win_v2_{dataset}"
    _ex_n_key = f"extra_ret_n_v2_{dataset}"
    _ex_more_key = f"extra_ret_more_v2_{dataset}"
    if st.session_state.get(_ex_win_key) not in ROLL_WINDOWS:
        st.session_state[_ex_win_key] = 20
    if st.session_state.get(_ex_n_key) not in (3, 5, 10):
        st.session_state[_ex_n_key] = 5
    _more = st.session_state.get(_ex_more_key)
    if not isinstance(_more, list):
        st.session_state[_ex_more_key] = list(DEFAULT_PREFS["extra_ret_more"])
    else:
        _win = st.session_state.get(_ex_win_key, 20)
        st.session_state[_ex_more_key] = [
            int(x) for x in _more if int(x) in ROLL_WINDOWS and int(x) != int(_win)
        ]
    _es_win_key = f"extra_str_win_{dataset}"
    _es_n_key = f"extra_str_n_{dataset}"
    _es_more_key = f"extra_str_more_{dataset}"
    if st.session_state.get(_es_win_key) not in ROLL_WINDOWS:
        st.session_state[_es_win_key] = 20
    if st.session_state.get(_es_n_key) not in (3, 5, 10):
        st.session_state[_es_n_key] = 5
    _es_more = st.session_state.get(_es_more_key)
    if not isinstance(_es_more, list):
        st.session_state[_es_more_key] = list(DEFAULT_PREFS["extra_str_more"])
    else:
        _es_win = st.session_state.get(_es_win_key, 20)
        st.session_state[_es_more_key] = [
            int(x) for x in _es_more if int(x) in ROLL_WINDOWS and int(x) != int(_es_win)
        ]
    pct, origin = load_pct(dataset, _mtime(dataset))

    if DATASETS[dataset].provider in ("sw", "em", "ths"):
        refresh_today = st.checkbox(
            "强制刷新当日板块K（已最新也重拉）",
            value=False,
            key=f"refresh_today_{dataset}",
            help="默认跳过已到目标日的板块，只补缺日。盘中要覆盖当日价再勾选。",
        )

        def _clear_after_update(*, clear_stocks: bool = False) -> None:
            st.session_state.pop(f"end_date_{dataset}", None)
            load_pct.clear()
            cached_grid_html.clear()
            cached_mainlines.clear()
            get_calendar.clear()
            _fetch_index_ohlc.clear()
            if clear_stocks:
                get_sector_stocks.clear()
                get_sector_stock_pct.clear()
                st.session_state.pop("_mb_snap", None)
                st.session_state.pop("_mb_data_key", None)

        b1, b2 = st.columns(2)
        with b1:
            do_sectors = st.button("更新板块最新", type="primary", width="stretch",
                                   help="只拉板块指数K，不算成分股；计算时不联网")
        with b2:
            do_stocks = st.button(
                "更新个股最新", width="stretch",
                help="拉全市场成分名单/报价 + 个股K缺日；较慢，与板块分开",
                disabled=DATASETS[dataset].provider != "ths",
            )

        if do_sectors:
            bar = st.progress(0.0, text="准备：板块行情…")

            def prog_s(i: int, n: int, name: str) -> None:
                bar.progress(min(i / max(n, 1), 1.0), text=f"板块 {i}/{n} {name}")

            with st.spinner("正在更新板块指数（不同步成分股）…"):
                res = store.update(
                    dataset, progress=prog_s, refresh_today=bool(refresh_today),
                    sync_members=False,
                )
            (st.error if res.error else st.success)(res.summary())
            _clear_after_update(clear_stocks=False)
            st.rerun()

        if do_stocks:
            bar = st.progress(0.0, text="准备：成分股…")

            def prog_k(i: int, n: int, name: str) -> None:
                bar.progress(min(i / max(n, 1), 1.0), text=f"个股 {i}/{n} {name}")

            with st.spinner("正在更新成分股名单/报价与个股K缺日…"):
                res = store.update_stocks(dataset, progress=prog_k)
            (st.error if res.error else st.success)(res.summary())
            if not res.error and res.members <= 0:
                st.warning("未拉到成分股，请稍后重试或检查网络。")
            _clear_after_update(clear_stocks=True)
            st.rerun()

        cache = store.bars_path(dataset)
        if cache.exists() and not pct.empty:
            st.caption(
                f"缓存最新日: {pd.Timestamp(pct['date'].max()):%Y-%m-%d} · "
                "计算/点选只用本地；「更新板块」与「更新个股」分开按需点。"
            )
        elif DATASETS[dataset].provider == "ths":
            _kind = DATASETS[dataset].ths_kind or "industry"
            _lab = "概念" if _kind == "concept" else "一级行业"
            st.caption(f"同花顺{_lab}：先「更新板块」，需要成分表时再「更新个股」。")
        else:
            st.caption(f"缓存: `{cache}`" + (" (未生成)" if not cache.exists() else ""))
    st.divider()

    lookback = st.select_slider(
        "每屏显示交易日", options=[5, 10, 20, 40, 60, 120, 250],
        format_func=lambda n: {60: "60 (约3个月)", 120: "120 (约半年)", 250: "250 (约一年)"}.get(n, str(n)),
        key="lookback",
    )
    n_sectors = max(int(pct["name"].nunique()), 1) if not pct.empty else 10
    top_pick = st.select_slider(
        "显示前 N 名", options=[5, 8, 10, 12, 16, 20, 30, 50, "全部"], key="top_pick",
    )
    top_n = n_sectors if top_pick == "全部" else min(int(top_pick), n_sectors)
    board = st.radio("榜单", ["涨幅榜", "跌幅榜"], horizontal=True, key="board")
    with st.expander("表内滚动条", expanded=True):
        _rk = f"roll_show_n_{dataset}"
        _rw = f"ret_window_{dataset}"
        _sw = f"strength_window_{dataset}"
        _eo = f"extra_ret_on_{dataset}"
        _eso = f"extra_str_on_{dataset}"

        roll_show_n = st.radio(
            "主条显示名次",
            [3, 5, 10],
            horizontal=True,
            help="主区间涨幅条、强度条各显示前几名",
            key=_rk,
        )
        ret_window = st.radio(
            "主区间涨幅周期",
            list(ROLL_WINDOWS),
            horizontal=True,
            help="青绿「区」主条周期",
            key=_rw,
        )
        strength_window = st.radio(
            "强度次数周期",
            list(ROLL_WINDOWS),
            horizontal=True,
            help="紫色「强」条主周期，可与涨幅周期不同",
            key=_sw,
        )
        extra_ret_on = st.toggle(
            "附加区间涨幅条",
            help="再加青绿「区」条；改动会自动保存，下次打开沿用",
            key=_eo,
        )
        extra_ret_specs: tuple[tuple[int, int], ...] = ()
        if extra_ret_on:
            ex1, ex2 = st.columns(2)
            with ex1:
                extra_ret_window = st.selectbox(
                    "附加涨幅周期（交易日）",
                    list(ROLL_WINDOWS),
                    help="可选 3/5/10/20；与主条相同时只显示一条",
                    key=_ex_win_key,
                )
            with ex2:
                extra_ret_show_n = st.selectbox(
                    "附加涨幅显示名次",
                    [3, 5, 10],
                    help="该附加条显示前几名",
                    key=_ex_n_key,
                )
            more_extra = st.multiselect(
                "更多附加涨幅周期",
                [w for w in ROLL_WINDOWS if w != int(extra_ret_window)],
                help="同一「附加显示名次」下可再挂多条区间涨幅",
                key=_ex_more_key,
            )
            specs = [(int(extra_ret_window), int(extra_ret_show_n))]
            specs.extend((int(w), int(extra_ret_show_n)) for w in more_extra)
            extra_ret_specs = tuple(specs)
        extra_str_on = st.toggle(
            "附加强度条",
            help="再加紫色「强」条；改动会自动保存，下次打开沿用",
            key=_eso,
        )
        extra_str_specs: tuple[tuple[int, int], ...] = ()
        if extra_str_on:
            es1, es2 = st.columns(2)
            with es1:
                extra_str_window = st.selectbox(
                    "附加强度周期（交易日）",
                    list(ROLL_WINDOWS),
                    help="可选 3/5/10/20；与主强度条相同时只显示一条",
                    key=_es_win_key,
                )
            with es2:
                extra_str_show_n = st.selectbox(
                    "附加强度显示名次",
                    [3, 5, 10],
                    help="该附加强度条显示前几名",
                    key=_es_n_key,
                )
            more_str = st.multiselect(
                "更多附加强度周期",
                [w for w in ROLL_WINDOWS if w != int(extra_str_window)],
                help="同一「附加强度显示名次」下可再挂多条强度排行",
                key=_es_more_key,
            )
            str_specs = [(int(extra_str_window), int(extra_str_show_n))]
            str_specs.extend((int(w), int(extra_str_show_n)) for w in more_str)
            extra_str_specs = tuple(str_specs)
    all_dates = [pd.Timestamp(d) for d in sorted(pct.dropna(subset=["pct_change"])["date"].unique())] if not pct.empty else []
    with st.expander("寻找主线", expanded=True):
        _ml_on_key = f"mainline_on_{dataset}"
        mainline_on = st.toggle(
            "启用主线识别",
            help="主线=选定周期内日涨幅排行榜出现次数最多的板块；关闭为默认，改动自动保存",
            key=_ml_on_key,
        )
        mainline_mode = st.radio(
            "主线周期方式",
            ["快捷天数", "自填起止日期"],
            horizontal=True,
            disabled=not mainline_on,
            help="快捷=近 N 个交易日；自填=按你选的起止交易日区间识别主线故事",
        )
        mainline_start: pd.Timestamp | None = None
        mainline_range_end: pd.Timestamp | None = None
        mainline_label_extra = ""
        mainline_lookback = 20
        if mainline_mode == "自填起止日期" and all_dates:
            _dmin = all_dates[0].date()
            _dmax = all_dates[-1].date()
            # 默认：最近约 1 个月
            _default_start = all_dates[max(0, len(all_dates) - 20)].date()
            c_a, c_b = st.columns(2)
            with c_a:
                _raw_start = st.date_input(
                    "主线起点",
                    value=_default_start,
                    min_value=_dmin,
                    max_value=_dmax,
                    disabled=not mainline_on,
                    key=f"ml_start_{dataset}",
                )
            with c_b:
                _raw_end = st.date_input(
                    "主线终点",
                    value=_dmax,
                    min_value=_dmin,
                    max_value=_dmax,
                    disabled=not mainline_on,
                    key=f"ml_end_{dataset}",
                )
            _ts0 = pd.Timestamp(_raw_start)
            _ts1 = pd.Timestamp(_raw_end)
            if _ts0 > _ts1:
                _ts0, _ts1 = _ts1, _ts0
            # 对齐到区间内交易日
            _in = [d for d in all_dates if _ts0 <= d <= _ts1]
            if not _in:
                # 起点取 ≥ 所选日的首个交易日，终点取 ≤ 所选日的末个交易日
                _ge = [d for d in all_dates if d >= _ts0]
                _le = [d for d in all_dates if d <= _ts1]
                if _ge and _le and _ge[0] <= _le[-1]:
                    _in = [d for d in all_dates if _ge[0] <= d <= _le[-1]]
            if _in:
                mainline_start = _in[0]
                mainline_range_end = _in[-1]
                mainline_lookback = len(_in)
                mainline_label_extra = (
                    f"{mainline_start:%Y-%m-%d}~{mainline_range_end:%Y-%m-%d}（{mainline_lookback}日）"
                )
                st.caption(f"已对齐交易日：{mainline_label_extra}")
            else:
                mainline_lookback = 20
                st.warning("所选日期内无交易日，请调整起止日期。")
        else:
            _ml_days_mode = st.radio(
                "天数设定",
                ["常用档", "任意天数"],
                horizontal=True,
                disabled=not mainline_on,
                key=f"ml_days_mode_{dataset}",
            )
            if _ml_days_mode == "任意天数":
                mainline_lookback = int(st.number_input(
                    "回看交易日数",
                    min_value=5,
                    max_value=max(5, len(all_dates) or 500),
                    value=20,
                    step=1,
                    disabled=not mainline_on,
                    key=f"ml_custom_n_{dataset}",
                    help="任意正整数交易日；表内主线条按「近 N 日上榜次数最多」滚动",
                ))
            else:
                mainline_lookback = int(st.select_slider(
                    "快捷周期",
                    options=list(MAINLINE_LOOKBACKS),
                    value=20,
                    format_func=lambda n: {
                        20: "20（约1个月）",
                        60: "60（约3个月）",
                        120: "120（约半年）",
                        250: "250（约一年）",
                    }.get(n, str(n)),
                    disabled=not mainline_on,
                    help="表内主线条每天一列看「近 N 日谁最强」；故事段同此回看",
                ))
            mainline_label_extra = f"近{mainline_lookback}日"
        mainline_show_n = st.slider(
            "表内主线显示名次",
            min_value=1,
            max_value=10,
            step=1,
            disabled=not mainline_on,
            help="粉红「主」条每天显示前几名最强势板块（1～10）",
            key=f"mainline_show_n_{dataset}",
        )
        mainline_hit_n = st.select_slider(
            "排行榜口径：日涨幅前 N",
            options=[5, 8, 10, 12, 15],
            disabled=not mainline_on,
            help="统计「进日涨幅前 N」的次数；次数最多者即主线",
            key=f"mainline_hit_n_{dataset}",
        )
    end_date = None
    if all_dates:
        end_key = f"end_date_{dataset}"
        if st.session_state.get(end_key) not in all_dates:
            st.session_state[end_key] = all_dates[-1]

        def shift_end(step: int) -> None:
            i = all_dates.index(st.session_state[end_key]) + step
            st.session_state[end_key] = all_dates[min(max(i, 0), len(all_dates) - 1)]

        st.caption(f"可查看 {all_dates[0]:%Y-%m-%d} ~ {all_dates[-1]:%Y-%m-%d}，共 {len(all_dates)} 个交易日")
        b1, b2, b3 = st.columns(3)
        b1.button("◀ 更早", on_click=shift_end, args=(-lookback,), width="stretch", help="向前翻一屏")
        b2.button("最新", on_click=shift_end, args=(len(all_dates),), width="stretch")
        b3.button("更晚 ▶", on_click=shift_end, args=(lookback,), width="stretch", help="向后翻一屏")
        end_date = st.select_slider("截止日期（拖动可回看任意一天）", options=all_dates, key=end_key,
                                    format_func=lambda d: d.strftime("%Y-%m-%d"))
    with st.expander("显示设置"):
        scheme = st.radio("配色", ["红涨绿跌 (A股)", "绿涨红跌"], key="scheme")
        red_up = scheme.startswith("红涨")
        newest_left = st.toggle("最新日期在左", key="newest_left")
        cap = st.slider("色阶满格 (|涨跌幅| %)", 1.0, 10.0, step=0.5, key="cap")
        color_pivot = st.toggle("透视表着色（大表会变慢）", key="color_pivot")
    with st.expander("K线图设置", expanded=True):
        chart_pos = st.radio("位置", ["右侧", "表格下方"], horizontal=True, key="chart_pos")
        chart_w = st.slider(
            "图表宽度 %", 15, 100, key="chart_w",
            help="右侧布局：K 线栏占整行的比例；越大 K 线越容易看清",
        )
        chart_h = st.slider(
            "图表高度 px", 300, 1400, key="chart_h", step=20,
            help="板块 K 线区域高度；看不清时可再拉高",
        )
        chart_bars = st.slider(
            "K线根数", 30, 500, key="chart_bars", step=10,
            help="加载并绘制多少根 K 线。根数越少，每根越宽；根数越多，每根越细",
        )
        candle_span = st.slider(
            "一屏可见根数（调粗细）", 12, 300, key="candle_span", step=2,
            help="数值越小，屏幕上每根 K 线越宽（推荐 20～30）；可滚轮再缩放",
        )

    _collect_and_save_prefs(dataset)
    st.caption("K线/侧栏设置改完即保存到本地，下次打开沿用（含位置、宽高、根数）。")

# ------------------------------------------------------------------ main
kind, note = ORIGIN_NOTE[origin]
st.title(f"板块复盘 · {DATASETS[dataset].label}")
getattr(st, kind)(note, icon="ℹ️")
if pct.empty:
    st.stop()

dates = window_dates(pct, lookback, end_date)
pv = pivot_pct(pct, dates)
gaps = missing_trading_days(pct, get_calendar(), dates) if origin != "ocr" else {}
if gaps:
    st.warning("上游数据缺失交易日：" + "；".join(f"{v}（{k} 列为多日累计涨跌幅，表头标 ※）" for k, v in gaps.items()))
ascending = board == "跌幅榜"
latest = pv.columns[-1]
order = pv[latest].sort_values(ascending=ascending, na_position="last").index.tolist()
# Drop a mark_date that is no longer on this screen (e.g. after flipping pages).
if st.session_state.get("mark_date") not in set(pv.columns):
    st.session_state.pop("mark_date", None)

_ml_rs = mainline_start.strftime("%Y-%m-%d") if mainline_start is not None else ""
_ml_re = mainline_range_end.strftime("%Y-%m-%d") if mainline_range_end is not None else ""
grid_html = cached_grid_html(
    dataset, _mtime(dataset), lookback, (end_date or dates[-1]).strftime("%Y-%m-%d"),
    top_n, ascending, cap, red_up, newest_left, tuple(sorted(gaps.items())),
    int(roll_show_n), int(ret_window), int(strength_window), min(15, max(top_n, 10)),
    bool(mainline_on), int(mainline_lookback), int(mainline_hit_n), int(mainline_show_n),
    str(mainline_label_extra or ""), _ml_rs, _ml_re,
    tuple(extra_ret_specs),
    tuple(extra_str_specs),
)
grid_sig = hashlib.md5(grid_html.encode(), usedforsecurity=False).hexdigest()


@st.fragment
def grid_and_chart() -> None:
    """Only this block re-runs on a table click, so the sidebar / pivot tabs stay put."""
    if st.session_state.get("sector_pick") not in order:
        st.session_state["sector_pick"] = order[0]
    mark_date = st.session_state.get("mark_date")

    if chart_pos == "右侧":
        left, right = st.columns([max(100 - chart_w, 1), chart_w], gap="small")
        pick_slot = right
    else:
        pick_slot = st.columns([1, 3])[0]
        left = st.container()
        # Width % for the chart panel; leftover columns are empty margin.
        w = max(15, min(chart_w, 100))
        if w >= 100:
            right = st.container()
        else:
            right, _ = st.columns([w, 100 - w], gap="small")
    with pick_slot:
        sector = st.selectbox(
            "选中板块（高亮 + 走势）", order, key="sector_pick",
            help="点击上方排名表或在此下拉；下方成分股表会跟着当前选中板块",
        )
        _fol = st.session_state.get("_members_sector")
        if _fol != sector:
            st.session_state["_members_sector"] = sector
            if _fol is not None:
                st.session_state.pop("stock_pick", None)
                st.session_state.pop("_mb_snap", None)
                st.session_state.pop("_mb_data_key", None)
                st.rerun()  # 让下方成分股面板跟选

    # Ship the big HTML only when the ranking itself changed; clicks just send highlight + date.
    grid_payload: dict = {"sig": grid_sig, "highlight": sector, "markDate": mark_date or ""}
    if st.session_state.get("_grid_sig") != grid_sig:
        grid_payload["html"] = grid_html
        st.session_state["_grid_sig"] = grid_sig

    with left:
        st.html(
            "<style>"
            ".rk-root,.rk-wrap{max-height:none!important;height:auto!important;}"
            ".rk-wrap{overflow-y:hidden!important;overflow-x:auto!important;}"
            "div:has(>.rk-root){max-height:none!important;height:auto!important;overflow:visible!important;}"
            "</style>"
        )
        tip = f"蓝框 = {sector}"
        if mark_date:
            tip += f"；橙框/蓝竖线 = {mark_date}"
        st.caption(
            f"{pv.shape[0]} 个板块 × {pv.shape[1]} 个交易日（{pv.columns[0]} ~ {latest}），每列按当日涨跌幅"
            f"{'降序' if not ascending else '升序'}，第 1 名在最上。"
            f"**点击任意格子选中板块并定位到该日**（{tip}）"
        )
        _ml_tip = (
            f"粉红「主」条={mainline_label_extra or f'近{mainline_lookback}日'}**上榜最多**前{mainline_show_n}；"
            if mainline_on else ""
        )
        st.caption(
            f"{_ml_tip}"
            f"青绿条=近{ret_window}日区间涨幅前{roll_show_n}"
            + (
                "；" + "；".join(f"近{w}日前{n}" for w, n in extra_ret_specs)
                if extra_ret_specs else ""
            )
            + f"；紫条=近{strength_window}日强度前{roll_show_n}"
            + (
                "；" + "；".join(f"近{w}日强前{n}" for w, n in extra_str_specs)
                if extra_str_specs else ""
            )
            + "；琥珀条=行业涨跌家数。"
        )
        rank_grid_component(
            data=grid_payload,
            key="rank_grid",
            on_pick_change=_on_grid_pick,
            height="content",
        )

    up_c = "rgb(%d,%d,%d)" % (UP_RED if red_up else DOWN_GREEN)
    dn_c = "rgb(%d,%d,%d)" % (DOWN_GREEN if red_up else UP_RED)

    def _title_day_pct(frame: pd.DataFrame, day: str | None) -> str:
        """Title suffix: · MM-DD +x.xx% for the marked (or last) session."""
        if frame is None or frame.empty or "pct_change" not in frame.columns:
            return ""
        row = None
        if day:
            hit = frame[frame["date"] == pd.Timestamp(day)]
            if not hit.empty:
                row = hit.iloc[0]
        if row is None:
            ok = frame.dropna(subset=["pct_change"])
            if ok.empty:
                return ""
            row = ok.iloc[-1]
            day = pd.Timestamp(row["date"]).strftime("%Y-%m-%d")
        p = row.get("pct_change")
        if pd.isna(p):
            return ""
        return f" · {pd.Timestamp(day):%m-%d} {float(p):+.2f}%"

    with right:
        missing_days, n_est = [], 0
        try:
            if origin != "ocr":
                candles, missing_days, n_est = sector_candles(
                    pct, sector, end_date, chart_bars, get_calendar(), include_date=mark_date,
                )
                # 先取当日涨跌幅再 rebase（rebase 只改 OHLC，保留 pct_change）
                _sec_pct = _title_day_pct(candles, mark_date)
                candles = rebase_ohlc_to_pct(candles)
                _sec_title = f"{sector} · 相对涨幅{_sec_pct}"
                fig = candle_figure(
                    candles, _sec_title, chart_h, up_c, dn_c,
                    mark_date=mark_date, visible_bars=candle_span,
                    y_title="相对涨跌幅", zero_line=True,
                )
            else:
                s = pct[(pct["name"] == sector) & pct["date"].isin(dates)].sort_values("date")
                cum = ((1 + s["pct_change"].fillna(0) / 100).cumprod() - 1) * 100
                fig = go.Figure(go.Scatter(x=s["date"].dt.strftime("%y-%m-%d"), y=cum, mode="lines+markers", name="累计%"))
                if mark_date and mark_date in set(s["date"].dt.strftime("%Y-%m-%d")):
                    fig.add_vline(x=pd.Timestamp(mark_date).strftime("%y-%m-%d"), line_width=2, line_dash="dash",
                                  line_color="#1f6fe5")
                _ocr_pct = ""
                if mark_date and mark_date in pv.columns and sector in pv.index and pd.notna(pv.loc[sector, mark_date]):
                    _ocr_pct = f" · {pd.Timestamp(mark_date):%m-%d} {float(pv.loc[sector, mark_date]):+.2f}%"
                fig.update_layout(yaxis_title="窗口累计涨跌幅 % (仅上榜日)", height=chart_h,
                                  margin=dict(l=8, r=8, t=30, b=8), showlegend=False,
                                  title=f"{sector}{_ocr_pct}")
            st.plotly_chart(fig, width="stretch", config={"scrollZoom": True, "displaylogo": False})
        except Exception as e:  # noqa: BLE001
            st.warning(f"板块 K 线绘制失败：{e}")

        # 板块 K 线正下方：上证指数（独立渲染，避免被板块图异常拖死；标题已在图内）
        try:
            _sh = get_index_ohlc("sh000001")
            if _sh.empty:
                st.caption("上证指数暂无数据，请稍后刷新或检查网络。")
            else:
                _sh_c, _, _ = ohlc_candles(
                    _sh, end_date, chart_bars, calendar=get_calendar(), include_date=mark_date,
                )
                if _sh_c.empty:
                    st.caption("上证指数窗口内无K线，可调整截止日期或 K 线根数。")
                else:
                    _sh_pct = _title_day_pct(_sh_c, mark_date)
                    # 与板块图同高，便于直观对照；下限 420，避免过矮
                    _sh_h = max(420, int(chart_h))
                    st.plotly_chart(
                        candle_figure(
                            _sh_c, f"上证指数{_sh_pct}", _sh_h, up_c, dn_c,
                            mark_date=mark_date, visible_bars=candle_span,
                        ),
                        width="stretch",
                        config={"scrollZoom": True, "displaylogo": False},
                        key="shanghai_kline",
                    )
        except Exception as e:  # noqa: BLE001
            st.warning(f"上证指数 K 线绘制失败：{e}")
        notes = []
        if mark_date:
            notes.append(f"定位日 {mark_date}（蓝色虚线）")
        if missing_days:
            notes.append(f"灰色竖条 = 上游无数据的交易日：{', '.join(missing_days)}")
        if n_est:
            notes.append(f"{n_est} 根 K 线上游只有收盘价，按「开盘 = 前收」估算（悬停可见）")
        st.caption("滚轮缩放、拖动平移，双击复位。" + ("；".join(notes) if notes else ""))
        kpi_day = mark_date if mark_date in pv.columns else latest
        row = pv.loc[sector]
        cum = ((1 + row.fillna(0) / 100).prod() - 1) * 100
        hits = int((pv.rank(ascending=ascending, method="min") <= top_n).loc[sector].sum())
        day = f"{row[kpi_day]:+.2f}%" if pd.notna(row[kpi_day]) else "—"
        st.html(
            f"<div class='kpi'><div>{pd.Timestamp(kpi_day):%m-%d} 涨跌幅<b>{day}</b></div>"
            f"<div>{len(dates)}日累计<b>{cum:+.2f}%</b></div>"
            f"<div>进{board}前{top_n}<b>{hits} 次</b></div></div>"
        )


def sector_members_panel() -> None:
    """选中板块的同花顺风格成分股榜单；跟 ``sector_pick``（点表/下拉）同步，不单独 fragment。"""
    sector = st.session_state.get("sector_pick") or (order[0] if order else "")
    if not sector:
        return
    sector_code = _sector_code_by_name(dataset, sector, pct)
    _mp = members_path(dataset)
    _bp = stock_bars_path()
    _qp = stock_quotes_path()
    _bust = (
        (_mp.stat().st_mtime if _mp.exists() else 0.0)
        + (_bp.stat().st_mtime if _bp.exists() else 0.0)
        + (_qp.stat().st_mtime if _qp.exists() else 0.0)
        + float(st.session_state.get("_mb_pull_n", 0))
        + (hash(sector) % 10_000)
    )
    if not sector_code:
        st.caption("找不到该板块的同花顺代码，请先更新板块列表。")
        return

    # 表头点击排序状态（默认：3日均排名升序）
    if "mb_sort_col" not in st.session_state:
        st.session_state["mb_sort_col"] = "3日均排名"
    if st.session_state.get("mb_sort_col") in ("最新价", "前5日均排名", "前15日均排名", "前20日均排名"):
        st.session_state["mb_sort_col"] = "3日均排名"
    if "mb_sort_asc" not in st.session_state:
        st.session_state["mb_sort_asc"] = True
    # 从本地 prefs 恢复成分股控件（fragment 重跑时也保证有初值）
    _mb_prefs = st.session_state.get("_ui_prefs") or load_prefs()
    for _pk, _sk in (
        ("mb_n", f"mb_n_{dataset}"),
        ("mb_font", f"mb_font_{dataset}"),
        ("mb_regime", f"mb_regime_{dataset}"),
        ("mb_zoom", f"mb_zoom_{dataset}"),
        ("mb_chart_w", f"mb_chart_w_{dataset}"),
        ("mb_show_place", f"mb_show_place_{dataset}"),
        ("mb_rank_agg", f"mb_rank_agg_{dataset}"),
        ("mb_dn_custom", f"mb_dn_custom_{dataset}"),
        ("mb_prior_ret", f"mb_prior_ret_{dataset}"),
        ("mb_prior_dn", f"mb_prior_dn_{dataset}"),
        ("mb_prior_med", f"mb_prior_med_{dataset}"),
        ("mb_near_ret", f"mb_near_ret_{dataset}"),
    ):
        if _sk not in st.session_state and _pk in _mb_prefs:
            st.session_state[_sk] = _mb_prefs[_pk]
    r1, r2 = st.columns([3.2, 1.8])
    with r1:
        c1, c2, c3, c4, c5, c6 = st.columns([0.85, 0.85, 0.95, 1.0, 1.0, 0.95])
        with c1:
            show_n = st.selectbox(
                "显示条数", [20, 30, 50, 100, "全部"], key=f"mb_n_{dataset}",
            )
        with c2:
            mb_font = st.number_input(
                "字体 px", min_value=10, max_value=26, value=int(DEFAULT_PREFS["mb_font"]), step=1,
                key=f"mb_font_{dataset}",
                help="成分股表字体大小，可直接输入；会自动保存",
            )
        with c3:
            mb_regime = st.number_input(
                "涨跌统计日数", min_value=3, max_value=60, value=int(DEFAULT_PREFS["mb_regime"]), step=1,
                key=f"mb_regime_{dataset}",
                help="近 N 日统计板块涨/跌天数；会自动保存",
            )
        with c4:
            mb_zoom = st.slider(
                "榜单缩放", 0.85, 1.50, float(DEFAULT_PREFS["mb_zoom"]), 0.05,
                key=f"mb_zoom_{dataset}",
                help="整框再缩放（列宽一起变）；会自动保存",
            )
        with c5:
            mb_chart_w = st.slider(
                "个股K宽度 %", 15, 50, int(DEFAULT_PREFS["mb_chart_w"]), 1,
                key=f"mb_chart_w_{dataset}",
                help="右侧个股K线区域占比；会自动保存",
            )
        with c6:
            mb_show_place = st.toggle(
                "括号名次",
                key=f"mb_show_place_{dataset}",
                help="开启后均排名显示为 57.7(3)：分数+(板块内名次)，越小越靠前",
            )
    with r2:
        qcol, pull1, pull_n, pull2 = st.columns([3.2, 1.15, 0.7, 1.15])
        with qcol:
            name_filter = st.text_input(
                "筛选 名称/代码",
                value="",
                key=f"mb_q_{dataset}",
                placeholder="筛选成分股名称/代码，非选板块 · 点表头可排序",
            )
        with pull1:
            st.write("")
            do_pull_1d = st.button(
                "拉取成分(1日)",
                key=f"refetch_mb_1d_{sector}",
                width="stretch",
                help="刷新本板块名单/报价，个股K只重拉最近1天并合并进本地",
            )
        with pull_n:
            mb_pull_days = st.number_input(
                "N日",
                min_value=1, max_value=120, value=5, step=1,
                key=f"mb_pull_days_{dataset}",
                help="右侧按钮按此天数重拉个股K",
            )
        with pull2:
            st.write("")
            do_pull_nd = st.button(
                "拉取N日K",
                key=f"refetch_mb_nd_{sector}",
                width="stretch",
                help="刷新本板块名单/报价，并强制重拉近 N 天个股K合并进本地",
            )
    a1, a2, a3 = st.columns([2.2, 0.9, 2.0])
    with a1:
        mb_rank_agg = st.radio(
            "排名聚合（日内排名 → 窗口分数）",
            list(RANK_AGG_MODES),
            horizontal=True,
            key=f"mb_rank_agg_{dataset}",
            help="平均=算术均值；中位数=正中；1/2、1/3、2/3分位=排名从高到低取位。分数仍越小越强。",
        )
    with a2:
        dn_row, dn_btn = st.columns([1.35, 0.65])
        with dn_row:
            mb_dn_custom = st.number_input(
                "跌日自定义日数",
                min_value=3, max_value=120, value=int(DEFAULT_PREFS["mb_dn_custom"]), step=1,
                key=f"mb_dn_custom_{dataset}",
                help="跌自定列：近 N 个交易日里板块下跌日的排名聚合；改完请点右侧「更新」",
            )
        with dn_btn:
            st.write("")
            do_recalc_dn = st.button(
                "更新",
                key=f"mb_recalc_dn_{dataset}",
                width="stretch",
                help="按当前跌日自定义日数 / 前N·近N日设置重算成分表（不联网）",
            )
        _prior_key = f"mb_prior_ret_{dataset}"
        _prior_raw_key = f"mb_prior_ret_raw_{dataset}"
        if _prior_raw_key not in st.session_state:
            _seed_prior = st.session_state.get(_prior_key, DEFAULT_PREFS["mb_prior_ret"])
            if isinstance(_seed_prior, str):
                st.session_state[_prior_raw_key] = _seed_prior
            else:
                st.session_state[_prior_raw_key] = ",".join(
                    str(int(x)) for x in (_seed_prior or DEFAULT_PREFS["mb_prior_ret"])
                )
        mb_prior_ret_raw = st.text_input(
            "前N日涨跌幅列（不含最新日）",
            key=_prior_raw_key,
            help="逗号分隔任意日数，如 2,3,5,10,20（范围 1～120，不含最新交易日）",
        )
        mb_prior_ret = list(normalize_prior_ret_windows(mb_prior_ret_raw))
        st.session_state[_prior_key] = mb_prior_ret
        if mb_prior_ret:
            st.caption("前N日列：" + "、".join(f"前{n}日" for n in mb_prior_ret))
        _near_key = f"mb_near_ret_{dataset}"
        _near_raw_key = f"mb_near_ret_raw_{dataset}"
        if _near_raw_key not in st.session_state:
            _seed_near = st.session_state.get(_near_key, DEFAULT_PREFS["mb_near_ret"])
            if isinstance(_seed_near, str):
                st.session_state[_near_raw_key] = _seed_near
            else:
                st.session_state[_near_raw_key] = ",".join(
                    str(int(x)) for x in (_seed_near or DEFAULT_PREFS["mb_near_ret"])
                )
        mb_near_ret_raw = st.text_input(
            "近N日涨跌幅列（含最新日）",
            key=_near_raw_key,
            help="逗号分隔任意日数，如 2,3,5,7,15（范围 1～120，含最新交易日）",
        )
        mb_near_ret = list(normalize_near_ret_windows(mb_near_ret_raw))
        st.session_state[_near_key] = mb_near_ret
        if mb_near_ret:
            st.caption("近N日列：" + "、".join(f"近{n}日" for n in mb_near_ret))
    with a3:
        mb_prior_med = st.multiselect(
            "前N日排名列（不含最新日）",
            options=list(PRIOR_MEDIAN_WINDOWS),
            default=list(DEFAULT_PREFS["mb_prior_med"]),
            format_func=lambda n: f"前{n}日",
            key=f"mb_prior_med_{dataset}",
            help="不含最新交易日的前N日个股板块内排名聚合；跟随上方「排名聚合」（平均/中位/分位）；可多选",
        )
        mb_prior_dn = st.multiselect(
            "前N日跌中位列（不含最新日）",
            options=list(PRIOR_DOWN_WINDOWS),
            default=list(DEFAULT_PREFS["mb_prior_dn"]),
            format_func=lambda n: f"前{n}日",
            key=f"mb_prior_dn_{dataset}",
            help="不含最新交易日的前N日中，板块下跌日的个股排名/涨跌幅聚合（跟随上方排名聚合，如 2/3 分位）；可多选",
        )
    # fragment 内改控件也立刻落盘，下次打开恢复
    _collect_and_save_prefs(dataset)

    regime_n = max(3, min(int(mb_regime), 60))
    dn_custom_n = max(3, min(int(mb_dn_custom), 120))
    pull_days_n = max(1, min(int(mb_pull_days), 120))
    prior_wins = tuple(normalize_prior_ret_windows(mb_prior_ret))
    near_wins = tuple(normalize_near_ret_windows(mb_near_ret))
    ret_custom_n = prior_wins[-1] if prior_wins else 20

    if do_recalc_dn:
        get_sector_stocks.clear()
        st.session_state.pop("_mb_snap", None)
        st.session_state.pop("_mb_data_key", None)
        st.session_state["_mb_pull_n"] = int(st.session_state.get("_mb_pull_n", 0)) + 1
        st.rerun()

    do_pull_sector = bool(do_pull_1d or do_pull_nd)
    pull_bar_days = 1 if do_pull_1d else pull_days_n
    if do_pull_sector:
        get_sector_stocks.clear()
        get_sector_stock_pct.clear()
        st.session_state.pop("_mb_snap", None)
        st.session_state.pop("_mb_data_key", None)
        st.session_state["_mb_pull_n"] = int(st.session_state.get("_mb_pull_n", 0)) + 1
        pull_bust = float(_bust) + float(st.session_state["_mb_pull_n"])
        with st.spinner(f"正在拉取「{sector}」名单 + 个股K近{pull_bar_days}日…"):
            snap_new = get_sector_stocks(
                dataset, sector, sector_code, pull_bust,
                regime_lookback=regime_n, rank_agg=str(mb_rank_agg),
                down_custom=dn_custom_n, ret_custom=ret_custom_n, ensure=True,
                force_bar_days=pull_bar_days,
                near_ret_windows=near_wins, prior_ret_windows=prior_wins,
            )
        if snap_new is None or snap_new.empty:
            st.warning(f"「{sector}」拉取失败或无成分，请稍后重试。")
        else:
            # 拉取结果已落盘；快照留下次 rerun 直接用，避免重算读到旧缓存
            st.session_state["_mb_snap"] = snap_new
            st.session_state["_mb_keep_snap"] = True
            asof = (snap_new.attrs or {}).get("当日日期") or "—"
            st.success(
                f"已写入本地并刷新「{sector}」：{len(snap_new)} 只 · K近{pull_bar_days}日 · 当日 {asof}"
            )
        st.rerun()

    # 排序/筛选/缩放不重新取数：表值只跟板块+聚合参数+近N日+本地文件版本有关
    data_key = (
        dataset, sector, sector_code, regime_n, str(mb_rank_agg),
        dn_custom_n, prior_wins, near_wins, float(_bust),
    )
    def _snap_has_near(df: pd.DataFrame) -> bool:
        return all(f"近{w}日涨跌幅%" in df.columns for w in near_wins)

    def _snap_has_prior(df: pd.DataFrame) -> bool:
        return all(f"前{w}日涨跌幅%" in df.columns for w in prior_wins)

    try:
        if (
            st.session_state.pop("_mb_keep_snap", False)
            and isinstance(st.session_state.get("_mb_snap"), pd.DataFrame)
            and not st.session_state["_mb_snap"].empty
        ):
            snap = st.session_state["_mb_snap"]
            st.session_state["_mb_data_key"] = data_key
        elif (
            st.session_state.get("_mb_data_key") == data_key
            and isinstance(st.session_state.get("_mb_snap"), pd.DataFrame)
            and not st.session_state["_mb_snap"].empty
            and "昨日涨跌幅%" in st.session_state["_mb_snap"].columns
            and _snap_has_prior(st.session_state["_mb_snap"])
            and bool((st.session_state["_mb_snap"].attrs or {}).get("当日日期"))
            and (st.session_state["_mb_snap"].attrs or {}).get("当日来源") == "bars"
            and "前3日跌中位" in st.session_state["_mb_snap"].columns
            and "前3日跌中幅" in st.session_state["_mb_snap"].columns
            and "前100日跌中位" in st.session_state["_mb_snap"].columns
            and "前3日中位" in st.session_state["_mb_snap"].columns
            and "前5日中位" in st.session_state["_mb_snap"].columns
            and _snap_has_near(st.session_state["_mb_snap"])
            and "前3日综合分" in st.session_state["_mb_snap"].columns
            and "前3日综合2" in st.session_state["_mb_snap"].columns
            and "前日涨跌幅得分" in st.session_state["_mb_snap"].columns
            and "5日板块相似%" in st.session_state["_mb_snap"].columns
            and "10日板块相似%" in st.session_state["_mb_snap"].columns
            and "100日板块相似%" in st.session_state["_mb_snap"].columns
            and (st.session_state["_mb_snap"].attrs or {}).get("涨跌幅口径") == "prior"
            and (st.session_state["_mb_snap"].attrs or {}).get("名称口径") == "norm"
            and (st.session_state["_mb_snap"].attrs or {}).get("前3日得分口径") == "dn_minus_med"
            and (st.session_state["_mb_snap"].attrs or {}).get("板块相似口径") == "dir5_10_100"
        ):
            snap = st.session_state["_mb_snap"]
        else:
            # 只用本地缓存计算，绝不在算表时联网
            snap = get_sector_stocks(
                dataset, sector, sector_code, float(_bust),
                regime_lookback=regime_n, rank_agg=str(mb_rank_agg),
                down_custom=dn_custom_n, ret_custom=ret_custom_n, ensure=False,
                near_ret_windows=near_wins, prior_ret_windows=prior_wins,
            )
            st.session_state["_mb_snap"] = snap
            st.session_state["_mb_data_key"] = data_key
    except Exception as e:  # noqa: BLE001
        st.warning(f"成分股加载失败：{e}")
        snap = pd.DataFrame()

    if snap.empty:
        st.caption("本地无该板块成分股。请点上方「拉取该板块成分」，或侧栏「更新个股最新」。")
        return

    show = snap.copy()
    q = (name_filter or "").strip()
    if q:
        show = show[
            show["名称"].astype(str).str.contains(q, case=False, na=False)
            | show["代码"].astype(str).str.contains(q, case=False, na=False)
        ]
    if show.empty:
        st.caption("筛选后无结果，请调整条件。")
        return

    sort_col = str(st.session_state.get("mb_sort_col") or "3日均排名")
    if sort_col not in show.columns:
        sort_col = "3日均排名" if "3日均排名" in show.columns else (
            "当日涨跌幅%" if "当日涨跌幅%" in show.columns else show.columns[0]
        )
    ascending = bool(st.session_state.get("mb_sort_asc", True))
    show = show.sort_values(sort_col, ascending=ascending, na_position="last")
    if show_n != "全部":
        show = show.head(int(show_n))
    show = show.reset_index(drop=True)

    up_days = snap.attrs.get("涨日天数") if hasattr(snap, "attrs") else None
    dn_days = snap.attrs.get("跌日天数") if hasattr(snap, "attrs") else None
    if up_days is None or dn_days is None:
        # 缓存可能丢掉 attrs：按板块指数近 N 日重算涨跌天数
        try:
            sec = _sector_index_daily_pct(dataset, sector).dropna().sort_index().tail(regime_n)
            up_days = int((sec > 0).sum())
            dn_days = int((sec < 0).sum())
        except Exception:  # noqa: BLE001
            pass
    # 切换板块时清空旧选股；无选中则默认榜单第一只
    if st.session_state.get("_mb_sector") != sector:
        st.session_state["_mb_sector"] = sector
        st.session_state.pop("stock_pick", None)
    pick = st.session_state.get("stock_pick")
    snap_names = set(snap["名称"].astype(str))
    if not pick or pick not in snap_names:
        pick = str(show.iloc[0]["名称"]) if not show.empty else None
        if pick:
            st.session_state["stock_pick"] = pick

    board_html = members_board_html(
        show,
        sector_name=sector,
        sort_by=sort_col,
        ascending=ascending,
        highlight=pick,
        red_up=red_up,
        sector_up_days=up_days,
        sector_down_days=dn_days,
        regime_lookback=regime_n,
        zoom=float(mb_zoom),
        font_px=float(mb_font),
        show_place=bool(mb_show_place),
        place_from=snap,
        rank_agg=str(mb_rank_agg),
        down_custom=dn_custom_n,
        down5_days=snap.attrs.get("跌5日天数") if hasattr(snap, "attrs") else None,
        down10_days=snap.attrs.get("跌10日天数") if hasattr(snap, "attrs") else None,
        down20_days=snap.attrs.get("跌20日天数") if hasattr(snap, "attrs") else None,
        down_custom_days=snap.attrs.get("跌自定天数") if hasattr(snap, "attrs") else None,
        ret_custom=ret_custom_n,
        asof_date=snap.attrs.get("当日日期") if hasattr(snap, "attrs") else None,
        yday_date=snap.attrs.get("昨日日期") if hasattr(snap, "attrs") else None,
        prior_dn_show=tuple(
            int(x) for x in (mb_prior_dn or []) if int(x) in PRIOR_DOWN_WINDOWS
        ),
        prior_dn_days={
            w: snap.attrs.get(f"前{w}日跌天数")
            for w in PRIOR_DOWN_WINDOWS
            if hasattr(snap, "attrs") and snap.attrs.get(f"前{w}日跌天数") is not None
        },
        prior_med_show=tuple(
            int(x) for x in (mb_prior_med or []) if int(x) in PRIOR_MEDIAN_WINDOWS
        ),
        prior_ret_show=prior_wins,
        near_ret_show=near_wins,
    )
    _asof = snap.attrs.get("当日日期") if hasattr(snap, "attrs") else ""
    _pdn = ",".join(str(x) for x in (mb_prior_dn or []))
    _pmed = ",".join(str(x) for x in (mb_prior_med or []))
    _pret = ",".join(str(x) for x in prior_wins)
    _nret = ",".join(str(x) for x in near_wins)
    board_sig = hashlib.md5(
        (sector + sort_col + str(ascending) + str(up_days) + str(dn_days)
         + f"{mb_zoom:.2f}:{mb_font}:n{regime_n}:p{int(bool(mb_show_place))}"
         + f":{mb_rank_agg}:dn{dn_custom_n}:pr{_pret}:d{_asof}:pdn{_pdn}:pm{_pmed}:nr{_nret}"
         + str(pick or "") + board_html[:2000]).encode(),
        usedforsecurity=False,
    ).hexdigest()

    cw = max(15, min(int(mb_chart_w), 55))
    # 两列贴紧：尽量缩小 Streamlit 默认间隙
    st.html(
        "<style>"
        'div[data-testid="stHorizontalBlock"]:has(.mb-root){gap:0.2rem!important;}'
        'div[data-testid="stHorizontalBlock"]:has(.mb-root)>div{min-width:0;}'
        "</style>"
    )
    left, right = st.columns([max(100 - cw, 1), cw], gap="small")
    with left:
        if "mb_col_order" not in st.session_state:
            _prefs0 = st.session_state.get("_ui_prefs") or load_prefs()
            st.session_state["mb_col_order"] = list(_prefs0.get("mb_col_order") or [])
        mb_col_order = [
            str(x) for x in (st.session_state.get("mb_col_order") or []) if str(x).strip()
        ]
        members_board_component(
            data={"html": board_html, "sig": board_sig, "col_order": mb_col_order},
            key="members_board",
            on_sort_change=_on_members_board_event,
            on_pick_change=_on_members_board_event,
            on_col_order_change=_on_members_board_event,
        )
        arrow = "升序▲" if ascending else "降序▼"
        st.caption(
            f"当前排序：{sort_col} {arrow}（单击表头排序 · 拖拽表头调列序 · 点名称选股）· "
            "右侧个股K为窗口起点相对涨跌幅"
        )

    with right:
        if not pick:
            st.caption("点击名称查看个股 K 线")
        else:
            try:
                bars_long = get_sector_stock_pct(
                    dataset, sector, sector_code, float(_bust),
                )
                code = ""
                hit = snap.loc[snap["名称"].astype(str) == pick]
                if not hit.empty:
                    code = str(hit.iloc[0].get("代码", "") or "")
                if bars_long.empty or "name" not in bars_long.columns:
                    st.caption(f"{pick} 暂无 K 线，请先更新数据。")
                else:
                    raw = bars_long[bars_long["name"].astype(str) == pick].copy()
                    if raw.empty and code:
                        raw = bars_long[
                            bars_long["code"].astype(str).str.zfill(6) == code.zfill(6)
                        ].copy()
                    if raw.empty:
                        st.caption(f"{pick} 暂无 K 线缓存。")
                    else:
                        mark = st.session_state.get("mark_date")
                        candles, _, _ = ohlc_candles(
                            raw, end_date, chart_bars,
                            calendar=get_calendar(), include_date=mark,
                        )
                        day_pct = ""
                        if not candles.empty and "pct_change" in candles.columns:
                            row = None
                            if mark:
                                mh = candles[candles["date"] == pd.Timestamp(mark)]
                                if not mh.empty:
                                    row = mh.iloc[0]
                            if row is None:
                                ok = candles.dropna(subset=["pct_change"])
                                if not ok.empty:
                                    row = ok.iloc[-1]
                                    mark = pd.Timestamp(row["date"]).strftime("%Y-%m-%d")
                            if row is not None and pd.notna(row.get("pct_change")):
                                day_pct = (
                                    f" · {pd.Timestamp(mark):%m-%d} "
                                    f"{float(row['pct_change']):+.2f}%"
                                )
                        candles = rebase_ohlc_to_pct(candles)
                        up_c = "rgb(%d,%d,%d)" % (UP_RED if red_up else DOWN_GREEN)
                        dn_c = "rgb(%d,%d,%d)" % (DOWN_GREEN if red_up else UP_RED)
                        title = f"{pick}"
                        if code:
                            title += f" {code}"
                        # day_pct 为当日涨跌（与表「当日涨跌幅」同口径）；图本身是窗口相对涨幅
                        title += day_pct or " · 相对涨幅"
                        stk_h = max(380, int(chart_h * 0.72))
                        st.plotly_chart(
                            candle_figure(
                                candles, title, stk_h, up_c, dn_c,
                                mark_date=st.session_state.get("mark_date"),
                                visible_bars=candle_span,
                                y_title="相对涨跌幅", zero_line=True,
                            ),
                            width="stretch",
                            config={"scrollZoom": True, "displaylogo": False},
                            key=f"stock_kline_{sector}_{code or pick}",
                        )
                        st.caption("纵轴与板块相同：窗口首根收盘=0% · 点左侧名称切换")
            except Exception as e:  # noqa: BLE001
                st.warning(f"个股 K 线绘制失败：{e}")


grid_and_chart()
sector_members_panel()


def sector_screen_panel() -> None:
    """成分股下方：全板块前3日综合筛选表（同口径：跌幅得分 − 中位）。"""
    st.markdown("---")
    end_key = (end_date or dates[-1]).strftime("%Y-%m-%d") if dates else ""
    try:
        screen = cached_sector_screen(dataset, _mtime(dataset), end_key)
    except Exception as e:  # noqa: BLE001
        st.warning(f"全板块筛选表计算失败：{e}")
        return
    if screen is None or screen.empty:
        st.info("全板块筛选表暂无数据")
        return

    if "sb_sort_col" not in st.session_state:
        st.session_state["sb_sort_col"] = "前3日综合分"
    if "sb_sort_asc" not in st.session_state:
        st.session_state["sb_sort_asc"] = False
    sort_col = st.session_state.get("sb_sort_col") or "前3日综合分"
    if sort_col not in screen.columns:
        sort_col = "前3日综合分" if "前3日综合分" in screen.columns else screen.columns[0]
        st.session_state["sb_sort_col"] = sort_col
    ascending = bool(st.session_state.get("sb_sort_asc", False))

    # cache_data 会丢掉 DataFrame.attrs，用截止日期窗口回推 asof/yday
    asof = end_key
    yday = ""
    _asof_dates = window_dates(
        pct, 5, pd.Timestamp(end_key) if end_key else None,
    )
    if _asof_dates:
        asof = _asof_dates[-1].strftime("%Y-%m-%d")
        if len(_asof_dates) >= 2:
            yday = _asof_dates[-2].strftime("%Y-%m-%d")
    highlight = st.session_state.get("sector_pick")
    board_html = sectors_board_html(
        screen,
        sort_by=sort_col,
        ascending=ascending,
        highlight=highlight,
        red_up=red_up,
        zoom=1.0,
        font_px=14.0,
        asof_date=asof or None,
        yday_date=yday or None,
    )
    board_sig = hashlib.md5(
        (board_html + f"|{sort_col}|{ascending}|{highlight}|{asof}").encode(),
        usedforsecurity=False,
    ).hexdigest()
    sb_col_order = [
        str(x) for x in (st.session_state.get("sb_col_order") or []) if str(x).strip()
    ]
    members_board_component(
        data={"html": board_html, "sig": board_sig, "col_order": sb_col_order},
        key="sectors_board",
        on_sort_change=_on_sectors_board_event,
        on_pick_change=_on_sectors_board_event,
        on_col_order_change=_on_sectors_board_event,
    )
    arrow = "升序▲" if ascending else "降序▼"
    st.caption(
        f"全板块筛选 · 当前排序：{sort_col} {arrow}"
        "（单击表头排序 · 拖拽表头调列序 · 点名称选板块并刷新上方成分股）"
    )


sector_screen_panel()

# ---- 主线摘要（表格下方）----
ml_episodes = pd.DataFrame()
ml_phases = pd.DataFrame()
if mainline_on:
    if mainline_start is not None and mainline_range_end is not None:
        _ml_start = mainline_start.strftime("%Y-%m-%d")
        _ml_end = mainline_range_end.strftime("%Y-%m-%d")
    else:
        _ml_start = ""
        _ml_end = (end_date or dates[-1]).strftime("%Y-%m-%d")
    ml_episodes, ml_phases = cached_mainlines(
        dataset, _mtime(dataset), _ml_end, int(mainline_lookback), int(mainline_hit_n),
        _ml_start,
    )
    _asof = st.session_state.get("mark_date") or _ml_end
    _sum = summarize_at_date(ml_episodes, ml_phases, _asof)
    if not ml_episodes.empty:
        _c1, _c2, _c3, _c4 = st.columns(4)
        _c1.metric(
            "主线周期",
            mainline_label_extra if mainline_start is not None else f"{int(mainline_lookback)} 日",
        )
        _c2.metric("故事段", f"{len(ml_episodes)}")
        _c3.metric("主线板块（上榜最多）", str(_sum.get("板块") or "—"))
        _c4.metric("该主线当前阶段", str(_sum.get("阶段") or ("已结束" if not _sum.get("active") else "—")))

tab1, tab2, tab3, tab4 = st.tabs(["透视表 (板块 × 交易日)", "上榜统计", "排名明细", "寻找主线"])
with tab1:
    view = pv.reindex(order)
    if color_pivot:
        st.dataframe(
            view.style.format("{:+.2f}", na_rep="").background_gradient(
                cmap="RdYlGn_r" if red_up else "RdYlGn", vmin=-cap, vmax=cap, axis=None),
            width="stretch", height=420,
        )
    else:
        st.dataframe(view.round(2), width="stretch", height=420)
    st.download_button("下载透视表 CSV", view.to_csv(encoding="utf-8-sig").encode("utf-8-sig"),
                       file_name=f"{dataset}_pivot_{pv.columns[0]}_{latest}.csv", mime="text/csv")
with tab2:
    freq = topn_frequency(pv if not ascending else -pv, top_n)
    freq["区间涨跌幅%"] = topn_frequency(pv, top_n)["区间涨跌幅%"]
    st.dataframe(freq.rename(columns={"上榜次数": f"进{board}前{top_n}次数"}), width="stretch", height=420)
with tab3:
    rt = rank_table(pv, top_n, ascending=ascending)
    st.dataframe(rt, width="stretch", height=420, hide_index=True)
    st.download_button("下载排名明细 CSV", rt.to_csv(index=False).encode("utf-8-sig"),
                       file_name=f"{dataset}_ranks_{latest}.csv", mime="text/csv")
with tab4:
    if not mainline_on:
        st.warning("侧栏已关闭「启用主线识别」。打开后可查看自动切分的启动/震荡/拉升/结束。")
    elif ml_episodes.empty:
        st.warning("当前回看窗口内未识别到主线故事段，可加大回看天数或放宽上榜门槛。")
    else:
        if mainline_start is not None:
            _span_cap = f"自填区间 **{mainline_label_extra}**"
        else:
            _span_cap = f"以截止日期为终点回看 **{int(mainline_lookback)}** 个交易日"
        st.caption(
            f"{_span_cap}；故事段由数据自动起止。"
            f"主线按周期内上榜次数排序；阶段按该板块涨跌幅路径自动切分。"
        )
        st.markdown("**主线故事段**")
        st.dataframe(ml_episodes, width="stretch", hide_index=True, height=220)
        st.markdown("**阶段时间线**（启动 → 震荡 → 拉升 → 结束）")
        st.dataframe(ml_phases, width="stretch", hide_index=True, height=420)
        st.download_button(
            "下载主线阶段 CSV",
            ml_phases.to_csv(index=False).encode("utf-8-sig"),
            file_name=f"{dataset}_mainline_phases_{_ml_end}.csv",
            mime="text/csv",
        )
        st.download_button(
            "下载主线故事 CSV",
            ml_episodes.to_csv(index=False).encode("utf-8-sig"),
            file_name=f"{dataset}_mainline_episodes_{_ml_end}.csv",
            mime="text/csv",
        )

st.caption(
    "说明：本工具使用同花顺板块**指数价格**计算日涨跌幅（经 AKShare / 同花顺行情接口获取），"
    "不对概念/行业成分股做回溯重构；成分股随时间调整（漂移），历史排名反映的是当时指数本身的表现。"
    "「寻找主线」为规则化自动切分，仅供复盘参考。"
)
