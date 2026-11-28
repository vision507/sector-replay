"""Persist sidebar UI preferences across Streamlit restarts."""
from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)

PREFS_PATH = Path(__file__).resolve().parent.parent / "data" / "ui_prefs.json"

# 与当前常用布局对齐的出厂默认（可被本地文件覆盖）
DEFAULT_PREFS: dict[str, Any] = {
    "lookback": 20,
    "top_pick": 10,
    "board": "涨幅榜",
    "roll_show_n": 5,
    "ret_window": 5,
    "strength_window": 5,
    "extra_ret_on": True,
    "extra_ret_window": 20,
    "extra_ret_show_n": 5,
    "extra_ret_more": [10],
    "extra_str_on": True,
    "extra_str_window": 20,
    "extra_str_show_n": 5,
    "extra_str_more": [10],
    "mainline_on": False,
    "mainline_show_n": 3,
    "mainline_hit_n": 10,
    "scheme": "红涨绿跌 (A股)",
    "newest_left": True,
    "cap": 5.0,
    "color_pivot": False,
    "chart_pos": "右侧",
    "chart_w": 34,
    "chart_h": 640,
    "chart_bars": 120,
    "candle_span": 28,
    # 成分股榜单
    "mb_n": 30,
    "mb_font": 15,
    "mb_regime": 10,
    "mb_zoom": 1.05,
    "mb_chart_w": 26,
    "mb_show_place": False,
    "mb_rank_agg": "平均",
    "mb_dn_custom": 30,
    "mb_ret_custom": 20,
    "mb_prior_ret": [2, 3, 5, 10, 20],
    "mb_prior_dn": [3, 5, 10, 30],
    "mb_prior_med": [3, 5, 10, 30, 100],
    "mb_near_ret": [2, 3, 5, 10, 20],
    "mb_col_order": [],
}


def load_prefs() -> dict[str, Any]:
    prefs = dict(DEFAULT_PREFS)
    try:
        if PREFS_PATH.exists():
            raw = json.loads(PREFS_PATH.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                prefs.update({k: v for k, v in raw.items() if k in DEFAULT_PREFS})
    except Exception as e:  # noqa: BLE001
        log.warning("load ui prefs failed: %s", e)
    # sanitize
    more = prefs.get("extra_ret_more") or []
    if not isinstance(more, list):
        more = []
    prefs["extra_ret_more"] = [int(x) for x in more if int(x) in (3, 5, 10, 20)]
    more_s = prefs.get("extra_str_more") or []
    if not isinstance(more_s, list):
        more_s = []
    prefs["extra_str_more"] = [int(x) for x in more_s if int(x) in (3, 5, 10, 20)]
    for k in ("roll_show_n", "extra_ret_show_n", "extra_str_show_n"):
        if prefs.get(k) not in (3, 5, 10):
            prefs[k] = DEFAULT_PREFS[k]
    for k in ("ret_window", "strength_window", "extra_ret_window", "extra_str_window"):
        if prefs.get(k) not in (3, 5, 10, 20):
            prefs[k] = DEFAULT_PREFS[k]
    if prefs.get("board") not in ("涨幅榜", "跌幅榜"):
        prefs["board"] = "涨幅榜"
    if prefs.get("chart_pos") not in ("右侧", "表格下方"):
        prefs["chart_pos"] = "右侧"
    try:
        prefs["chart_w"] = max(15, min(100, int(prefs.get("chart_w", 34))))
    except (TypeError, ValueError):
        prefs["chart_w"] = 34
    try:
        prefs["chart_h"] = max(300, min(1400, int(prefs.get("chart_h", 640))))
    except (TypeError, ValueError):
        prefs["chart_h"] = 640
    try:
        prefs["chart_bars"] = max(30, min(500, int(prefs.get("chart_bars", 120))))
    except (TypeError, ValueError):
        prefs["chart_bars"] = 120
    try:
        prefs["candle_span"] = max(12, min(300, int(prefs.get("candle_span", 28))))
    except (TypeError, ValueError):
        prefs["candle_span"] = 28
    # 成分股榜单
    mb_n = prefs.get("mb_n", 30)
    if mb_n != "全部":
        try:
            mb_n = int(mb_n)
        except (TypeError, ValueError):
            mb_n = 30
        if mb_n not in (20, 30, 50, 100):
            mb_n = 30
    prefs["mb_n"] = mb_n
    try:
        prefs["mb_font"] = max(10, min(26, int(prefs.get("mb_font", 15))))
    except (TypeError, ValueError):
        prefs["mb_font"] = 15
    try:
        prefs["mb_regime"] = max(3, min(60, int(prefs.get("mb_regime", 10))))
    except (TypeError, ValueError):
        prefs["mb_regime"] = 10
    try:
        prefs["mb_zoom"] = max(0.85, min(1.50, round(float(prefs.get("mb_zoom", 1.05)), 2)))
    except (TypeError, ValueError):
        prefs["mb_zoom"] = 1.05
    try:
        prefs["mb_chart_w"] = max(15, min(50, int(prefs.get("mb_chart_w", 26))))
    except (TypeError, ValueError):
        prefs["mb_chart_w"] = 26
    prefs["mb_show_place"] = bool(prefs.get("mb_show_place", False))
    if prefs.get("mb_rank_agg") not in ("平均", "中位数", "1/2分位", "1/3分位", "2/3分位"):
        prefs["mb_rank_agg"] = "平均"
    try:
        prefs["mb_dn_custom"] = max(3, min(120, int(prefs.get("mb_dn_custom", 30))))
    except (TypeError, ValueError):
        prefs["mb_dn_custom"] = 30
    try:
        prefs["mb_ret_custom"] = max(2, min(120, int(prefs.get("mb_ret_custom", 20))))
    except (TypeError, ValueError):
        prefs["mb_ret_custom"] = 20
    prior_dn = prefs.get("mb_prior_dn") or []
    if not isinstance(prior_dn, list):
        prior_dn = []
    prefs["mb_prior_dn"] = [int(x) for x in prior_dn if int(x) in (3, 5, 10, 30, 100)]
    prior_med = prefs.get("mb_prior_med") or []
    if not isinstance(prior_med, list):
        prior_med = []
    prefs["mb_prior_med"] = [int(x) for x in prior_med if int(x) in (3, 5, 10, 30, 100)]
    def _clean_day_list(raw, fallback: list[int]) -> list[int]:
        if isinstance(raw, str):
            raw = [p.strip() for p in raw.replace("，", ",").split(",")]
        if not isinstance(raw, list):
            raw = []
        cleaned: list[int] = []
        for x in raw:
            try:
                n = int(float(str(x).strip()))
            except (TypeError, ValueError):
                continue
            if 1 <= n <= 120 and n not in cleaned:
                cleaned.append(n)
        return cleaned or list(fallback)

    prefs["mb_near_ret"] = _clean_day_list(
        prefs.get("mb_near_ret"), list(DEFAULT_PREFS["mb_near_ret"]),
    )
    prior_ret = prefs.get("mb_prior_ret")
    if not prior_ret:
        # 兼容旧版：用固定列 + 自定日数拼一份
        legacy = [2, 3, 5, 10]
        try:
            legacy.append(int(prefs.get("mb_ret_custom", 20)))
        except (TypeError, ValueError):
            legacy.append(20)
        prior_ret = legacy
    prefs["mb_prior_ret"] = _clean_day_list(prior_ret, list(DEFAULT_PREFS["mb_prior_ret"]))
    col_order = prefs.get("mb_col_order") or []
    if not isinstance(col_order, list):
        col_order = []
    prefs["mb_col_order"] = [str(x) for x in col_order if str(x).strip()]
    return prefs


def save_prefs(prefs: dict[str, Any]) -> None:
    try:
        PREFS_PATH.parent.mkdir(parents=True, exist_ok=True)
        out = {k: prefs.get(k, DEFAULT_PREFS[k]) for k in DEFAULT_PREFS}
        PREFS_PATH.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception as e:  # noqa: BLE001
        log.warning("save ui prefs failed: %s", e)
