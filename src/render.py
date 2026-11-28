"""HTML ranking heatmap: rows = rank, columns = trading days, cell = sector + pct.

Footer strips (same table, same date columns):
  - 区间涨幅 bands (3/5/10/20)
  - 强度次数 bands (3/5/10/20)
  - 行业涨跌家数
"""
from __future__ import annotations

import html

import pandas as pd

UP_RED = (214, 39, 40)
DOWN_GREEN = (22, 150, 70)
WEEKDAY = "一二三四五六日"

GRID_CSS = """
/* height:auto + overflow-y:hidden：纵向随内容铺满、不出现表内竖滑；横向仍可滑 */
.rk-wrap{overflow-x:auto;overflow-y:hidden;height:auto;max-height:none!important;border:1px solid #ddd;border-radius:6px;background:#fff}
.rk-root{height:auto!important;max-height:none!important;overflow:visible!important}
table.rk th{z-index:2}
table.rk th:first-child{left:0;z-index:3}
table.rk td.rn{z-index:1}
table.rk{border-collapse:collapse;font-size:12px;font-family:'PingFang SC','Microsoft YaHei',sans-serif;white-space:nowrap}
table.rk th{position:sticky;top:0;background:#fafafa;color:#333;font-weight:600;padding:4px 6px;border-bottom:1px solid #ddd;text-align:center}
table.rk th .wd{font-weight:400;color:#999;font-size:11px}
table.rk th.gap{color:#b26a00;background:#fff6e5}
table.rk th.mk{background:#d6e6ff;color:#1f6fe5}
table.rk td{padding:3px 5px;border:1px solid #fff;color:#222;cursor:pointer}
table.rk td:not(.rn):hover{outline:1px solid #555;outline-offset:-1px}
table.rk td.w{color:#fff}
table.rk td i{font-style:normal;display:inline-block;width:58px;overflow:hidden;text-overflow:ellipsis;vertical-align:bottom}
table.rk td b{display:inline-block;width:46px;text-align:right;font-variant-numeric:tabular-nums}
table.rk td.hl{outline:2px solid #1f6fe5;outline-offset:-2px;box-shadow:inset 0 0 0 999px rgba(31,111,229,.18)}
table.rk td.mk{outline:2px solid #f0a500;outline-offset:-2px}
table.rk td.hl.mk{outline:2px solid #1f6fe5;box-shadow:inset 0 0 0 999px rgba(31,111,229,.28)}
table.rk td.rn{background:#fafafa;color:#666;text-align:center;padding:0 6px;font-weight:600;position:sticky;left:0;min-width:0}
/* 主线条（周期内上榜次数最多） */
table.rk tr.ml-sep td{background:#fdf2f8;border-top:2px solid #db2777;height:6px;padding:0}
table.rk tr.ml-lab td{background:#fdf2f8;color:#9d174d;font-size:11px;font-weight:600;padding:4px 6px;border-bottom:1px solid #fbcfe8;cursor:default}
table.rk tr.ml-lab td.rn{background:#fce7f3;color:#9d174d}
table.rk tr.ml td{background:#fdf2f8;color:#9d174d;border:1px solid #fbcfe8;cursor:pointer}
table.rk tr.ml td.rn{background:#fce7f3;color:#be185d}
table.rk tr.ml td i{color:#9d174d;width:70px}
table.rk tr.ml td b{color:#db2777;width:auto;margin-left:2px;font-weight:600}
table.rk tr.ml td.hl{outline:2px solid #db2777;outline-offset:-2px;box-shadow:inset 0 0 0 999px rgba(219,39,119,.12)}
table.rk tr.ml td.mk{outline:2px solid #f472b6;outline-offset:-2px}
/* 区间涨幅条 */
table.rk tr.ret-sep td{background:#ecfdf5;border-top:2px solid #0d9488;height:6px;padding:0}
table.rk tr.ret-lab td{background:#ecfdf5;color:#0f766e;font-size:11px;font-weight:600;padding:4px 6px;border-bottom:1px solid #99f6e4;cursor:default}
table.rk tr.ret-lab td.rn{background:#ccfbf1;color:#0f766e}
table.rk tr.ret td{background:#f0fdfa;color:#115e59;border:1px solid #ccfbf1;cursor:pointer}
table.rk tr.ret td.rn{background:#ccfbf1;color:#0f766e}
table.rk tr.ret td i{color:#115e59;width:70px}
table.rk tr.ret td b{color:#0d9488;width:auto;margin-left:2px;font-weight:600}
table.rk tr.ret td.hl{outline:2px solid #0d9488;outline-offset:-2px;box-shadow:inset 0 0 0 999px rgba(13,148,136,.14)}
table.rk tr.ret td.mk{outline:2px solid #14b8a6;outline-offset:-2px}
/* 强度次数条 */
table.rk tr.roll-sep td{background:#eef2ff;border-top:2px solid #6366f1;height:6px;padding:0}
table.rk tr.roll-lab td{background:#eef2ff;color:#4338ca;font-size:11px;font-weight:600;padding:4px 6px;border-bottom:1px solid #c7d2fe;cursor:default}
table.rk tr.roll-lab td.rn{background:#e0e7ff;color:#4338ca}
table.rk tr.roll td{background:#f5f3ff;color:#5b21b6;border:1px solid #ede9fe;cursor:pointer}
table.rk tr.roll td.rn{background:#ede9fe;color:#6d28d9}
table.rk tr.roll td i{color:#5b21b6;width:70px}
table.rk tr.roll td b{color:#7c3aed;width:auto;margin-left:2px;font-weight:600}
table.rk tr.roll td.hl{outline:2px solid #7c3aed;outline-offset:-2px;box-shadow:inset 0 0 0 999px rgba(124,58,237,.14)}
table.rk tr.roll td.mk{outline:2px solid #a855f7;outline-offset:-2px}
/* 上证 / 涨跌家数 */
table.rk tr.mkt-sep td{background:#fff7ed;border-top:2px solid #ea580c;height:6px;padding:0}
table.rk tr.mkt-lab td{background:#fff7ed;color:#c2410c;font-size:11px;font-weight:600;padding:4px 6px;border-bottom:1px solid #fed7aa;cursor:default}
table.rk tr.mkt-lab td.rn{background:#ffedd5;color:#c2410c}
table.rk tr.mkt td{background:#fffbeb;color:#9a3412;border:1px solid #ffedd5;cursor:default;white-space:normal;line-height:1.25;vertical-align:middle}
table.rk tr.mkt td.rn{background:#ffedd5;color:#c2410c;white-space:nowrap}
table.rk tr.mkt td b{color:#ea580c;width:auto;font-weight:600;display:block;text-align:left}
table.rk tr.mkt td .up{color:#dc2626}
table.rk tr.mkt td .dn{color:#16a34a}
table.rk tr.mkt td .sh-line{display:block}
"""


def _mix(rgb: tuple[int, int, int], alpha: float) -> str:
    r, g, b = (round(255 + (c - 255) * alpha) for c in rgb)
    return f"#{r:02x}{g:02x}{b:02x}"


def cell_colors(pct: float, cap: float, red_up: bool) -> tuple[str, str]:
    if pct is None or pd.isna(pct) or pct == 0:
        return "#f4f4f4", "#555"
    up = pct > 0
    rgb = (UP_RED if up else DOWN_GREEN) if red_up else (DOWN_GREEN if up else UP_RED)
    a = min(abs(pct) / cap, 1.0)
    bg = _mix(rgb, 0.12 + 0.78 * a)
    fg = "#fff" if a > 0.55 else "#222"
    return bg, fg


def _header(d: str, gap: str | None) -> str:
    ts = pd.Timestamp(d)
    if gap:
        return (f"<th data-d={d} class='gap' title='上游缺失交易日 {gap}，本列为多日累计涨跌幅'>{ts.month}月{ts.day}日※"
                f"<br><span class='wd'>含{gap[5:]}</span></th>")
    return f"<th data-d={d}>{ts.month}月{ts.day}日<br><span class='wd'>周{WEEKDAY[ts.weekday()]}</span></th>"


def ranking_html(
    grid: dict[str, list[tuple[str, float]]],
    top_n: int,
    cap: float = 5.0,
    red_up: bool = True,
    newest_left: bool = True,
    highlight: str | None = None,
    mark_date: str | None = None,
    gaps: dict[str, str] | None = None,
    ret_bands: list[tuple[str, dict[str, list[tuple[str, float]]]]] | None = None,
    roll_bands: list[tuple[str, dict[str, list[tuple[str, int, float]]]]] | None = None,
    mainline_grid: dict[str, list[tuple[str, float, int]]] | None = None,
    mainline_label: str = "主线：近N日排行榜上榜最多",
    breadth: dict[str, tuple[int, int, int]] | None = None,
    breadth_label: str = "行业涨跌家数（本表板块）",
) -> str:
    """Daily ranks + footer strips sharing the same date columns."""
    dates = list(grid)
    if newest_left:
        dates = dates[::-1]
    gaps = gaps or {}
    head = "<tr><th>排名</th>" + "".join(_header(d, gaps.get(d)) for d in dates) + "</tr>"
    body: list[str] = []
    esc: dict[str, str] = {}

    for r in range(top_n):
        tds = [f"<td class=rn>{r + 1}</td>"]
        for d in dates:
            items = grid[d]
            if r >= len(items):
                tds.append("<td></td>")
                continue
            name, pct = items[r]
            bg, fg = cell_colors(pct, cap, red_up)
            cls = " ".join(
                c for c in (
                    "w" if fg == "#fff" else "",
                    "hl" if name == highlight else "",
                    "mk" if d == mark_date and name == highlight else "",
                ) if c
            )
            label = esc.get(name) or esc.setdefault(name, html.escape(name))
            attr = f' class="{cls}"' if cls else ""
            tds.append(
                f'<td data-d={d} data-n="{label}" style=background:{bg}{attr}>'
                f"<i>{label}</i><b>{pct:+.2f}%</b></td>"
            )
        body.append("<tr>" + "".join(tds) + "</tr>")

    # ---- 主线：每个日期列 = 近 N 日排行榜上榜次数最多 ----
    if mainline_grid:
        body.append(
            "<tr class='ml-sep'><td class=rn></td>"
            + "".join(f"<td data-d={d}></td>" for d in dates)
            + "</tr>"
        )
        body.append(
            f"<tr class='ml-lab'><td class=rn>主</td>"
            f"<td colspan='{len(dates)}'>{html.escape(mainline_label)}</td></tr>"
        )
        max_r = max((len(mainline_grid.get(d, [])) for d in dates), default=0)
        for r in range(max_r):
            tds = [f"<td class=rn>M{r + 1}</td>"]
            for d in dates:
                items = mainline_grid.get(d) or []
                if r >= len(items):
                    tds.append("<td></td>")
                    continue
                name, cum_pct, hits = items[r]
                label = esc.get(name) or esc.setdefault(name, html.escape(name))
                cls = " ".join(
                    c for c in (
                        "hl" if name == highlight else "",
                        "mk" if d == mark_date and name == highlight else "",
                    ) if c
                )
                attr = f' class="{cls}"' if cls else ""
                tds.append(
                    f'<td data-d={d} data-n="{label}"{attr}>'
                    f"<i>{label}</i><b>{int(hits)}次·{cum_pct:+.2f}%</b></td>"
                )
            body.append("<tr class=ml>" + "".join(tds) + "</tr>")

    # ---- ① 滚动区间涨幅（每个周期一条带）----
    for band_i, (lab, ret_grid) in enumerate(ret_bands or []):
        body.append(
            "<tr class='ret-sep'><td class=rn></td>"
            + "".join(f"<td data-d={d}></td>" for d in dates)
            + "</tr>"
        )
        body.append(
            f"<tr class='ret-lab'><td class=rn>区</td>"
            f"<td colspan='{len(dates)}'>{html.escape(lab)}</td></tr>"
        )
        max_r = max((len(ret_grid.get(d, [])) for d in dates), default=0)
        for r in range(max_r):
            tds = [f"<td class=rn>Z{r + 1}</td>"]
            for d in dates:
                items = ret_grid.get(d) or []
                if r >= len(items):
                    tds.append("<td></td>")
                    continue
                name, cum_pct = items[r]
                label = esc.get(name) or esc.setdefault(name, html.escape(name))
                cls = " ".join(
                    c for c in (
                        "hl" if name == highlight else "",
                        "mk" if d == mark_date and name == highlight else "",
                    ) if c
                )
                attr = f' class="{cls}"' if cls else ""
                tds.append(
                    f'<td data-d={d} data-n="{label}"{attr}>'
                    f"<i>{label}</i><b>{cum_pct:+.2f}%</b></td>"
                )
            body.append("<tr class=ret>" + "".join(tds) + "</tr>")

    # ---- ② 滚动强度（上榜次数，每个周期一条带）----
    for lab, roll_grid in roll_bands or []:
        body.append(
            "<tr class='roll-sep'><td class=rn></td>"
            + "".join(f"<td data-d={d}></td>" for d in dates)
            + "</tr>"
        )
        body.append(
            f"<tr class='roll-lab'><td class=rn>强</td>"
            f"<td colspan='{len(dates)}'>{html.escape(lab)}</td></tr>"
        )
        max_r = max((len(roll_grid.get(d, [])) for d in dates), default=0)
        for r in range(max_r):
            tds = [f"<td class=rn>R{r + 1}</td>"]
            for d in dates:
                items = roll_grid.get(d) or []
                if r >= len(items):
                    tds.append("<td></td>")
                    continue
                name, hits, pct_sum = items[r]
                label = esc.get(name) or esc.setdefault(name, html.escape(name))
                cls = " ".join(
                    c for c in (
                        "hl" if name == highlight else "",
                        "mk" if d == mark_date and name == highlight else "",
                    ) if c
                )
                attr = f' class="{cls}"' if cls else ""
                tds.append(
                    f'<td data-d={d} data-n="{label}"{attr}>'
                    f"<i>{label}</i><b>{int(hits)}次（{pct_sum:+.1f}）</b></td>"
                )
            body.append("<tr class=roll>" + "".join(tds) + "</tr>")

    # ---- ③ 行业涨跌家数（上证区/日涨幅条已关闭，K 线在右侧保留）----
    if breadth:
        body.append(
            "<tr class='mkt-sep'><td class=rn></td>"
            + "".join(f"<td data-d={d}></td>" for d in dates)
            + "</tr>"
        )
        body.append(
            f"<tr class='mkt-lab'><td class=rn>市</td>"
            f"<td colspan='{len(dates)}'>{html.escape(breadth_label)}</td></tr>"
        )
        tds = ["<td class=rn>涨跌</td>"]
        for d in dates:
            trip = breadth.get(d)
            if not trip:
                tds.append("<td></td>")
            else:
                up, down, flat = trip
                tds.append(
                    f"<td data-d={d}><b>"
                    f"<span class=up>↑{up}</span> "
                    f"<span class=dn>↓{down}</span> "
                    f"→{flat}</b></td>"
                )
        body.append("<tr class=mkt>" + "".join(tds) + "</tr>")

    return (
        f"<style>{GRID_CSS}</style>"
        f"<div class='rk-wrap'><table class='rk'><thead>{head}</thead>"
        f"<tbody>{''.join(body)}</tbody></table></div>"
    )


# ---------------------------------------------------------------------------
# 同花顺风格：板块成分股榜单（单表多列，红涨绿跌）
# ---------------------------------------------------------------------------

MEMBERS_BOARD_CSS = """
.mb-wrap{font-family:'PingFang SC','Microsoft YaHei',sans-serif;color:#222;background:#fff;border:1px solid #e5e7eb;border-radius:4px;overflow:hidden;display:block;width:fit-content;max-width:100%;margin-left:0;box-sizing:border-box;vertical-align:top}
.mb-head{padding:6px 8px 4px;border-bottom:1px solid #eee;background:#fafafa}
.mb-title{font-size:1.15em;font-weight:700;margin:0 0 3px}
.mb-title span{font-weight:400;font-size:0.85em;color:#666;margin-left:6px}
.mb-stats{display:flex;flex-wrap:wrap;gap:4px 10px;font-size:0.85em;color:#555;align-items:baseline}
.mb-stats b{font-size:1.05em;font-weight:700;margin-left:2px}
.mb-stats .up{color:#dc2626}.mb-stats .dn{color:#16a34a}.mb-stats .neu{color:#334155}
.mb-scroll{overflow:auto;max-height:62vh;width:100%}
/* 列紧凑：窄 padding / 固定内容宽，右对齐贴紧个股K */
table.mb{border-collapse:separate;border-spacing:0;width:max-content;font-size:1em;white-space:nowrap;table-layout:fixed}
table.mb thead th{position:sticky;top:0;z-index:2;background:#f3f4f6;color:#374151;font-weight:600;
  padding:0.28em 0.22em;border-bottom:1px solid #d1d5db;text-align:right;cursor:default;user-select:none;
  line-height:1.2;overflow:hidden;text-overflow:ellipsis}
table.mb thead th.sortable{cursor:pointer}
table.mb thead th.sortable:hover{filter:brightness(0.96)}
table.mb thead th.active{outline:2px solid #2563eb;outline-offset:-2px}
table.mb thead th .arrow{margin-left:1px;font-size:0.75em;opacity:.85}
table.mb thead th .grip{position:absolute;top:0;right:0;width:5px;height:100%;cursor:col-resize;z-index:3}
table.mb thead th .grip:hover,table.mb thead th .grip.dragging{background:rgba(37,99,235,.35)}
table.mb thead th.draggable-col{cursor:grab}
table.mb thead th.col-dragging{opacity:.55;cursor:grabbing}
table.mb thead th.col-drag-over{box-shadow:inset 3px 0 0 #2563eb}
table.mb thead th.l{text-align:left}
table.mb thead th.n{text-align:center;width:1.6em;min-width:1.6em;padding:0.28em 0.1em;cursor:default}
/* 表头按列类着色，便于区分种类 */
table.mb thead th.g-id{background:#e5e7eb;color:#1f2937}
table.mb thead th.g-ret{background:#ffedd5;color:#9a3412}
table.mb thead th.g-near-ret{background:#fed7aa;color:#9a3412}
table.mb thead th.g-quote{background:#f1f5f9;color:#334155}
table.mb thead th.g-near{background:#dbeafe;color:#1e40af}
table.mb thead th.g-prior{background:#ccfbf1;color:#0f766e}
table.mb thead th.g-up{background:#fee2e2;color:#b91c1c}
table.mb thead th.g-dn{background:#dcfce7;color:#15803d}
table.mb thead th.g-dnwin{background:#bbf7d0;color:#166534}
table.mb thead th.g-pdn{background:#fef3c7;color:#a16207}
table.mb thead th.g-pdnp{background:#fde68a;color:#854d0e}
table.mb thead th.g-combo{background:#e0e7ff;color:#3730a3}
table.mb thead th.g-sim{background:#fce7f3;color:#9d174d}
table.mb tbody td{padding:0.22em 0.2em;border-bottom:1px solid #f1f5f9;text-align:right;
  font-variant-numeric:tabular-nums;line-height:1.25;overflow:hidden;text-overflow:ellipsis}
table.mb tbody td.l{text-align:left;padding-left:0.22em;padding-right:0.2em}
table.mb tbody td.n{text-align:center;color:#9ca3af;padding:0.22em 0.1em;width:1.6em}
table.mb tbody tr:nth-child(even){background:#f8fafc}
table.mb tbody tr:hover{background:#eff6ff}
table.mb tbody tr.sel{background:#dbeafe}
/* 3日中位/均排名 板块内后40%（股性偏弱）：统一同色深绿底，避免深浅交替晃眼 */
table.mb tbody tr.weak,
table.mb tbody tr.weak:nth-child(even){background:#86efac}
table.mb tbody tr.weak:hover{background:#86efac}
table.mb tbody tr.weak.sel{background:#86efac;outline:2px solid #15803d;outline-offset:-2px}
table.mb tbody tr.weak .name{color:#14532d}
table.mb tbody tr.weak .code{color:#166534}
table.mb .code{color:#2563eb;font-weight:600}
table.mb .name{color:#ea580c;font-weight:600;cursor:pointer}
table.mb .up{color:#dc2626;font-weight:600}
table.mb .dn{color:#16a34a;font-weight:600}
table.mb .flat{color:#64748b}
table.mb .muted{color:#94a3b8}
table.mb .place{color:#64748b;font-weight:400;font-size:0.88em;margin-left:0.1em}
"""


def _mb_th_group(col_key: str | None) -> str:
    """表头色组 class：不同种类用不同底色。"""
    if not col_key:
        return "g-id"
    if col_key in ("代码", "名称"):
        return "g-id"
    if col_key in ("当日涨跌幅%", "昨日涨跌幅%"):
        return "g-ret"
    if (
        (col_key.startswith("前") and col_key.endswith("日涨跌幅%"))
        or col_key in (
            "2日涨跌幅%", "3日涨跌幅%", "五日涨跌幅%", "十日涨跌幅%", "自定涨跌幅%",
        )
    ):
        return "g-ret"
    if col_key.startswith("近") and col_key.endswith("日涨跌幅%"):
        return "g-near-ret"
    if col_key in ("市盈率", "换手率%", "量比", "成交量"):
        return "g-quote"
    if col_key.endswith("日均排名") and not col_key.startswith(("涨", "跌", "前")):
        return "g-near"
    if col_key.endswith("日中位") and col_key.startswith("前") and "跌" not in col_key:
        return "g-prior"
    if col_key == "涨日均排名":
        return "g-up"
    if col_key == "跌日均排名":
        return "g-dn"
    if col_key in ("跌5日均排名", "跌10日均排名", "跌20日均排名", "跌自定均排名"):
        return "g-dnwin"
    if col_key.endswith("日跌中位") and col_key.startswith("前"):
        return "g-pdn"
    if col_key.endswith("日跌中幅") and col_key.startswith("前"):
        return "g-pdnp"
    if col_key in ("前3日涨幅得分", "前日涨跌幅得分", "前3日综合分", "前3日综合2"):
        return "g-combo"
    if col_key == "板块相似%" or (
        col_key.endswith("日板块相似%") and col_key[0].isdigit()
    ):
        return "g-sim"
    return "g-id"


def _fmt_pct(v, signed: bool = True, place: int | None = None) -> tuple[str, str]:
    """Return (css_class, display_text).``place`` 为板块内名次时追加 ``(名次)``。"""
    if v is None or (isinstance(v, float) and pd.isna(v)):
        return "muted", "--"
    try:
        x = float(v)
    except (TypeError, ValueError):
        return "muted", "--"
    cls = "up" if x > 0 else ("dn" if x < 0 else "flat")
    txt = f"{x:+.2f}" if signed else f"{x:.2f}"
    if place is not None and place > 0:
        txt = f'{txt}<span class="place">({int(place)})</span>'
    return cls, txt


def _fmt_num(v, digits: int = 2) -> str:
    if v is None or (isinstance(v, float) and pd.isna(v)):
        return "--"
    try:
        x = float(v)
    except (TypeError, ValueError):
        return "--"
    if abs(x) >= 1e8:
        return f"{x / 1e8:.2f}亿"
    if abs(x) >= 1e4:
        return f"{x / 1e4:.2f}万"
    return f"{x:.{digits}f}"


def _fmt_vol(v) -> str:
    """成交量（股）→ 手/万手 可读。"""
    if v is None or (isinstance(v, float) and pd.isna(v)):
        return "--"
    try:
        x = float(v)
    except (TypeError, ValueError):
        return "--"
    hands = x / 100.0  # 股→手
    if abs(hands) >= 1e8:
        return f"{hands / 1e8:.2f}亿手"
    if abs(hands) >= 1e4:
        return f"{hands / 1e4:.2f}万手"
    return f"{hands:,.0f}手"


PRIOR_DOWN_WS = (3, 5, 10, 30, 100)
PRIOR_MEDIAN_WS = (3, 5, 10, 30, 100)
NEAR_RET_WS = (2, 3, 5, 10, 20)  # 仅默认参考；实际展示日数可自由配置
_NEAR_RET_COLS = tuple(f"近{w}日涨跌幅%" for w in NEAR_RET_WS)
_PRIOR_MED_COLS = tuple(f"前{w}日中位" for w in PRIOR_MEDIAN_WS)
_PRIOR_DN_COLS = tuple(f"前{w}日跌中位" for w in PRIOR_DOWN_WS)
_PRIOR_DN_PCT_COLS = tuple(f"前{w}日跌中幅" for w in PRIOR_DOWN_WS)

_RANK_SCORE_COLS = (
    "3日均排名", "5日均排名", "10日均排名", "20日均排名",
    "30日均排名", "60日均排名", "100日均排名",
    "涨日均排名", "跌日均排名",
    "跌5日均排名", "跌10日均排名", "跌20日均排名", "跌自定均排名",
) + _PRIOR_MED_COLS + _PRIOR_DN_COLS

# 涨跌幅列：括号内显示板块内名次（涨幅越高名次越靠前）；前N/近N 在渲染时按实际列补
_RET_PLACE_COLS = (
    "当日涨跌幅%", "昨日涨跌幅%",
) + _PRIOR_DN_PCT_COLS

# 综合/得分列：数值越大越好 → 名次 1（含跌幅得分：跌越多分越高）
_SCORE_PLACE_COLS = (
    "前3日涨幅得分", "前日涨跌幅得分", "前3日综合分", "前3日综合2",
    "5日板块相似%", "10日板块相似%", "100日板块相似%", "板块相似%",
)


def _fmt_rank(v, place: int | None = None) -> tuple[str, str]:
    """板块内均排名：数值越小越强。``place`` 为板块内名次时追加 ``(名次)``。"""
    if v is None or (isinstance(v, float) and pd.isna(v)):
        return "muted", "--"
    try:
        x = float(v)
    except (TypeError, ValueError):
        return "muted", "--"
    # 排名靠前（越小越好）标红，突出股性强
    if x <= 5:
        cls = "up"
    elif x <= 15:
        cls = "flat"
    else:
        cls = "muted"
    txt = f"{x:.1f}"
    if place is not None and place > 0:
        txt = f'{txt}<span class="place">({int(place)})</span>'
    return cls, txt


def members_board_html(
    df: pd.DataFrame,
    sector_name: str,
    sort_by: str = "当日涨跌幅%",
    ascending: bool = False,
    highlight: str | None = None,
    red_up: bool = True,
    sector_up_days: int | None = None,
    sector_down_days: int | None = None,
    regime_lookback: int = 10,
    zoom: float = 1.0,
    font_px: float = 15.0,
    show_place: bool = False,
    place_from: pd.DataFrame | None = None,
    rank_agg: str = "平均",
    down_custom: int = 30,
    down5_days: int | None = None,
    down10_days: int | None = None,
    down20_days: int | None = None,
    down_custom_days: int | None = None,
    ret_custom: int = 20,
    asof_date: str | None = None,
    yday_date: str | None = None,
    prior_dn_show: tuple[int, ...] | list[int] | None = None,
    prior_dn_days: dict[int, int] | None = None,
    prior_med_show: tuple[int, ...] | list[int] | None = None,
    prior_ret_show: tuple[int, ...] | list[int] | None = None,
    near_ret_show: tuple[int, ...] | list[int] | None = None,
) -> str:
    """同花顺风格成分股榜单 HTML。

    ``sector_up_days`` / ``sector_down_days``：近 N 日板块指数上涨/下跌天数，
    会显示在摘要栏，并写入「涨日/跌日均排名」表头。
    ``font_px``：表体基准字号（px）；``zoom`` 整体再缩放。
    ``show_place``：均排名后括号显示板块内名次（分数越小名次越靠前）。
    ``place_from``：名次计算用的全集（默认当前表；可传未截断的全成分）。
    ``rank_agg``：表头后缀（平均/中位数/1/2、1/3、2/3分位）。
    """
    if df is None or df.empty:
        return (
            f"<style>{MEMBERS_BOARD_CSS}</style>"
            f"<div class='mb-wrap'><div class='mb-head'><div class='mb-title'>"
            f"{html.escape(sector_name)} <span>暂无成分股</span></div></div></div>"
        )

    show = df.copy()
    for c in (
        "当日涨跌幅%", "昨日涨跌幅%", "3日涨跌幅%",
        "市盈率", "成交量", "换手率%", "量比",
        "3日均排名", "5日均排名", "10日均排名", "20日均排名",
        "30日均排名", "60日均排名", "100日均排名",
        "涨日均排名", "跌日均排名",
        "跌5日均排名", "跌10日均排名", "跌20日均排名", "跌自定均排名",
        *_PRIOR_MED_COLS,
        "前3日涨幅得分", "前日涨跌幅得分", "前3日综合分", "前3日综合2",
        "5日板块相似%", "10日板块相似%", "100日板块相似%", "板块相似%",
        *_PRIOR_DN_COLS,
        *_PRIOR_DN_PCT_COLS,
    ):
        if c in show.columns:
            show[c] = pd.to_numeric(show[c], errors="coerce")
    for c in show.columns:
        cs = str(c)
        if cs.endswith("日涨跌幅%") and (cs.startswith("前") or cs.startswith("近")):
            show[c] = pd.to_numeric(show[c], errors="coerce")

    if sort_by in show.columns:
        show = show.sort_values(sort_by, ascending=ascending, na_position="last")
    show = show.reset_index(drop=True)

    # 名次字典：所有计算列都带括号名次
    # - 涨跌幅 / 综合得分：数值越大 → 名次 1
    # - 均排名 / 前N位 / 跌中位：数值越小 → 名次 1
    place_by_code: dict[str, dict[str, int]] = {}
    universe = place_from if place_from is not None and not place_from.empty else show
    uni = universe.copy()
    if "代码" in uni.columns:
        def _fill_place(cols: tuple[str, ...], *, ascending: bool) -> None:
            for col in cols:
                if col not in uni.columns:
                    continue
                ranked = pd.to_numeric(uni[col], errors="coerce").rank(
                    method="min", ascending=ascending,
                )
                for code, pl in zip(uni["代码"].astype(str), ranked):
                    if pd.isna(pl):
                        continue
                    place_by_code.setdefault(str(code), {})[col] = int(pl)

        dyn_ret_place_cols = tuple(
            str(c) for c in uni.columns
            if str(c).endswith("日涨跌幅%")
            and (str(c).startswith("前") or str(c).startswith("近"))
        )
        _fill_place(_RET_PLACE_COLS + dyn_ret_place_cols, ascending=False)
        _fill_place(_SCORE_PLACE_COLS, ascending=False)
        _fill_place(_RANK_SCORE_COLS, ascending=True)

    # 3日均排名/中位（含最新日，跟随排名聚合）板块内排名后 40% → 股性偏弱，行标绿
    weak_codes: set[str] = set()
    if "代码" in uni.columns and "3日均排名" in uni.columns:
        med3 = pd.to_numeric(uni["3日均排名"], errors="coerce")
        n_valid = int(med3.notna().sum())
        if n_valid >= 5:
            # 名次 1=最好（分数越小越好）；后 40% = place > 0.6*n
            med_place = med3.rank(method="min", ascending=True)
            weak_mask = med_place > (n_valid * 0.6)
            weak_codes = set(
                uni.loc[weak_mask & med3.notna(), "代码"].astype(str).tolist()
            )

    # 摘要统计
    pct = show["当日涨跌幅%"] if "当日涨跌幅%" in show.columns else pd.Series(dtype=float)
    up_n = int((pct > 0).sum()) if len(pct) else 0
    dn_n = int((pct < 0).sum()) if len(pct) else 0
    flat_n = int(len(pct) - up_n - dn_n) if len(pct) else 0
    avg = float(pct.mean()) if len(pct) and pct.notna().any() else float("nan")
    # 摘要用「前5日」优先，否则取用户前N日列表里最接近 5 的一列
    ret5_col = "前5日涨跌幅%" if "前5日涨跌幅%" in show.columns else None
    if ret5_col is None:
        for c in show.columns:
            if str(c).startswith("前") and str(c).endswith("日涨跌幅%"):
                ret5_col = str(c)
                break
    ret5 = show[ret5_col] if ret5_col else pd.Series(dtype=float)
    avg5 = float(ret5.mean()) if len(ret5) and ret5.notna().any() else float("nan")
    avg_cls, avg_txt = _fmt_pct(avg)
    avg5_cls, avg5_txt = _fmt_pct(avg5)
    if not red_up:
        # 红跌绿涨时对调 class
        flip = {"up": "dn", "dn": "up"}
        avg_cls = flip.get(avg_cls, avg_cls)
        avg5_cls = flip.get(avg5_cls, avg5_cls)

    # 近 N 日板块涨跌天数（与涨日/跌日均排名口径一致）
    su = int(sector_up_days) if sector_up_days is not None else None
    sd = int(sector_down_days) if sector_down_days is not None else None
    flat_sec = None
    if su is not None and sd is not None:
        flat_sec = max(0, int(regime_lookback) - su - sd)
    regime_html = ""
    if su is not None and sd is not None:
        regime_html = (
            f"<span>近{int(regime_lookback)}日板块"
            f"<b class='neu'><span class='up'>涨{su}日</span> / "
            f"<span class='dn'>跌{sd}日</span>"
            + (f" / <span class='flat'>平{flat_sec}日</span>" if flat_sec else "")
            + "</b></span>"
        )

    z = max(0.7, min(float(zoom or 1.0), 2.0))
    fp = max(10.0, min(float(font_px or 15.0), 28.0))
    agg = str(rank_agg or "平均")
    near3_lab = {
        "平均": "3日均排名", "中位数": "3日中位", "1/2分位": "3日½位",
        "1/3分位": "3日⅓位", "2/3分位": "3日⅔位",
    }.get(agg, "3日均排名")
    weak_note = (
        f"<span> · <span class='dn'>绿行</span>="
        f"{html.escape(near3_lab)}"
        f"排名后40%（{len(weak_codes)}只，股性偏弱）</span>"
        if weak_codes else ""
    )
    head = (
        f"<div class='mb-head'>"
        f"<div class='mb-title'>{html.escape(sector_name)}"
        f"<span>板块个股共有 {len(show)} 只</span>"
        f"<span> · 排名聚合：{html.escape(agg)}</span>"
        f"{weak_note}</div>"
        f"<div class='mb-stats'>"
        f"<span>均涨幅<b class='{avg_cls}'>{avg_txt}%</b></span>"
        f"<span>5日均涨<b class='{avg5_cls}'>{avg5_txt}%</b></span>"
        f"<span>涨跌家数<b class='neu'><span class='up'>{up_n}</span>/"
        f"<span class='flat'>{flat_n}</span>/"
        f"<span class='dn'>{dn_n}</span></b></span>"
        f"{regime_html}"
        f"</div></div>"
    )

    # 表头：平均保持「N日均排名」；其他模式标明聚合方式
    def _rank_lab(n: int, *, prior: bool = False) -> str:
        prefix = f"前{n}日" if prior else f"{n}日"
        if agg == "平均":
            return f"{prefix}均排名"
        if agg == "中位数":
            return f"{prefix}中位"
        if agg == "1/2分位":
            return f"{prefix}½位"
        if agg == "1/3分位":
            return f"{prefix}⅓位"
        if agg == "2/3分位":
            return f"{prefix}⅔位"
        return f"{prefix}均排名"

    tag = {
        "平均": "均排名", "中位数": "中位", "1/2分位": "½位",
        "1/3分位": "⅓位", "2/3分位": "⅔位",
    }.get(agg, "均排名")
    if agg == "平均":
        up_lab = f"涨日均排名({su}日)" if su is not None else "涨日均排名"
        dn_lab = f"跌日均排名({sd}日)" if sd is not None else "跌日均排名"
    else:
        up_lab = f"涨日{tag}({su}日)" if su is not None else f"涨日{tag}"
        dn_lab = f"跌日{tag}({sd}日)" if sd is not None else f"跌日{tag}"

    def _dn_win_lab(win: int | str, n_down: int | None) -> str:
        if win == "自定":
            cn = max(3, int(down_custom or 30))
            base = f"跌自定{cn}日{tag}" if agg != "平均" else f"跌自定{cn}日均排名"
        else:
            base = f"跌{win}日{tag}" if agg != "平均" else f"跌{win}日均排名"
        if n_down is not None:
            return f"{base}({int(n_down)}日)"
        return base

    dn5_lab = _dn_win_lab(5, down5_days)
    dn10_lab = _dn_win_lab(10, down10_days)
    dn20_lab = _dn_win_lab(20, down20_days)
    dn_c_lab = _dn_win_lab("自定", down_custom_days)

    def _md_lab(iso: str | None) -> str:
        if not iso:
            return ""
        try:
            return pd.Timestamp(iso).strftime("%m-%d")
        except Exception:  # noqa: BLE001
            return str(iso)[-5:]

    asof_md = _md_lab(asof_date)
    yday_md = _md_lab(yday_date)
    day_lab = f"当日涨跌幅({asof_md})" if asof_md else "当日涨跌幅"
    yret_lab = f"昨日涨跌幅({yday_md})" if yday_md else "昨日涨跌幅"
    # 列序：身份 → 涨跌幅 → 报价 → 近N排名 → 前N中位 → 涨/跌日 → 跌窗 → 前N跌*
    show_prior_med = tuple(sorted(
        int(x) for x in (prior_med_show or ()) if int(x) in PRIOR_MEDIAN_WS
    ))
    show_prior = tuple(sorted(
        int(x) for x in (prior_dn_show or ()) if int(x) in PRIOR_DOWN_WS
    ))
    show_near_ret = tuple(sorted({
        int(x) for x in (near_ret_show or ())
        if str(x).strip().lstrip("-").isdigit() and 1 <= int(x) <= 120
    }))
    show_prior_ret = tuple(sorted({
        int(x) for x in (prior_ret_show or ())
        if str(x).strip().lstrip("-").isdigit() and 1 <= int(x) <= 120
    }))
    if not show_prior_ret:
        show_prior_ret = (2, 3, 5, 10, 20)
    prior_rank_tag = {
        "平均": "均位", "中位数": "中位", "1/2分位": "½位",
        "1/3分位": "⅓位", "2/3分位": "⅔位",
    }.get(agg, "中位")
    prior_pct_tag = {
        "平均": "均幅", "中位数": "中幅", "1/2分位": "½幅",
        "1/3分位": "⅓幅", "2/3分位": "⅔幅",
    }.get(agg, "中幅")
    pdn_days = prior_dn_days or {}
    cols = [
        ("#", "n", None),
        ("代码", "l", "代码"),
        ("名称", "l", "名称"),
        (day_lab, "", "当日涨跌幅%"),
        (yret_lab, "", "昨日涨跌幅%"),
    ]
    for w in show_prior_ret:
        cols.append((f"前{w}日涨跌幅", "", f"前{w}日涨跌幅%"))
    for w in show_near_ret:
        cols.append((f"近{w}日涨跌幅", "", f"近{w}日涨跌幅%"))
    cols.extend([
        ("市盈率", "", "市盈率"),
        ("换手率", "", "换手率%"),
        ("量比", "", "量比"),
        (_rank_lab(3), "", "3日均排名"),
        (_rank_lab(5), "", "5日均排名"),
        (_rank_lab(10), "", "10日均排名"),
        (_rank_lab(20), "", "20日均排名"),
        (_rank_lab(30), "", "30日均排名"),
        (_rank_lab(60), "", "60日均排名"),
        (_rank_lab(100), "", "100日均排名"),
    ])
    for w in show_prior_med:
        # 列键固定「前N日中位」；表头跟随排名聚合（均位/中位/分位）
        cols.append((f"前{w}日{prior_rank_tag}", "", f"前{w}日中位"))
    # 跌幅得分 − 前3日聚合位 = 综合分；跌幅得分 − 前日涨跌幅得分 = 综合2
    cols.append(("前3日跌幅得分", "", "前3日涨幅得分"))
    cols.append(("前日涨跌幅得分", "", "前日涨跌幅得分"))
    cols.append(("前3日综合分", "", "前3日综合分"))
    cols.append(("前3日综合2", "", "前3日综合2"))
    cols.append(("5日板块相似%", "", "5日板块相似%"))
    cols.append(("10日板块相似%", "", "10日板块相似%"))
    cols.append(("100日板块相似%", "", "100日板块相似%"))
    cols.extend([
        (up_lab, "", "涨日均排名"),
        (dn_lab, "", "跌日均排名"),
        (dn5_lab, "", "跌5日均排名"),
        (dn10_lab, "", "跌10日均排名"),
        (dn20_lab, "", "跌20日均排名"),
        (dn_c_lab, "", "跌自定均排名"),
    ])
    # 先全部跌中位，再全部跌中幅，按 N 升序
    for w in show_prior:
        n_dn = pdn_days.get(int(w))
        lab_pd = f"前{w}日跌{prior_rank_tag}"
        if n_dn is not None:
            lab_pd = f"{lab_pd}({int(n_dn)}日)"
        cols.append((lab_pd, "", f"前{w}日跌中位"))
    for w in show_prior:
        n_dn = pdn_days.get(int(w))
        lab_pp = f"前{w}日跌{prior_pct_tag}"
        if n_dn is not None:
            lab_pp = f"{lab_pp}({int(n_dn)}日)"
        cols.append((lab_pp, "", f"前{w}日跌中幅"))
    th_bits: list[str] = []
    for lab, cls, col_key in cols:
        grp = _mb_th_group(col_key)
        if not col_key:
            th_bits.append(f"<th class='{cls} {grp}'>{html.escape(lab)}</th>")
            continue
        active = col_key == sort_by
        arrow = ""
        if active:
            arrow = f"<span class='arrow'>{'▲' if ascending else '▼'}</span>"
        classes = f"{cls} {grp} sortable" + (" active" if active else "")
        tip = "点击排序，再点切换升降序"
        if col_key == "当日涨跌幅%":
            tip = (
                f"报价/最新交易日涨跌幅（{asof_date}）；括号为板块内名次"
                if asof_date else "最新交易日涨跌幅；括号为板块内名次"
            )
        elif col_key == "昨日涨跌幅%":
            tip = (
                f"上一交易日涨跌幅（{yday_date}，相对再前一日收盘）；括号为板块内名次"
                if yday_date else "上一交易日涨跌幅；括号为板块内名次"
            )
        elif col_key.startswith("前") and col_key.endswith("日涨跌幅%"):
            tip = "不含最新交易日的前 N 日累计涨跌幅；括号为板块内名次（涨幅越高越靠前）"
        elif col_key.startswith("近") and col_key.endswith("日涨跌幅%"):
            tip = "含最新交易日的近 N 日累计涨跌幅；括号为板块内名次"
        if col_key == "涨日均排名" and su is not None:
            tip = f"近{regime_lookback}日板块上涨 {su} 天；这些天里个股板块内排名聚合（越小越强）"
        elif col_key == "跌日均排名" and sd is not None:
            tip = f"近{regime_lookback}日板块下跌 {sd} 天；这些天里个股板块内排名聚合（越小越抗跌）"
        elif col_key == "跌5日均排名":
            tip = "近5个交易日中板块下跌日的个股排名聚合（越小越抗跌）"
        elif col_key == "跌10日均排名":
            tip = "近10个交易日中板块下跌日的个股排名聚合（越小越抗跌）"
        elif col_key == "跌20日均排名":
            tip = "近20个交易日中板块下跌日的个股排名聚合（越小越抗跌）"
        elif col_key == "跌自定均排名":
            tip = f"近{int(down_custom)}个交易日中板块下跌日的个股排名聚合（越小越抗跌）"
        elif col_key.endswith("日中位") and col_key.startswith("前") and "跌" not in col_key:
            tip = (
                f"不含最新交易日的前N日个股板块内排名{agg or '聚合'}"
                f"（越小越强；跟随上方「排名聚合」）"
            )
        elif col_key == "前3日涨幅得分":
            tip = "前3日涨跌幅板块内得分：跌得越多分越高"
        elif col_key == "前日涨跌幅得分":
            tip = "昨日涨跌幅板块内得分：跌得越多分越高"
        elif col_key == "前3日综合分":
            tip = (
                f"前3日跌幅得分 − 前3日{prior_rank_tag}；"
                f"{prior_rank_tag}越低综合分越高（越高越好）"
            )
        elif col_key == "前3日综合2":
            tip = "前3日跌幅得分 − 前日涨跌幅得分（越高越好：前3日跌多且昨日相对不弱）"
        elif col_key.endswith("日板块相似%") or col_key == "板块相似%":
            tip = (
                "近N个交易日：板块涨/红时个股也涨、板块跌/绿时个股也跌的占比；"
                "越高越贴板块；括号为板块内名次"
            )
        elif col_key.endswith("日跌中位") and col_key.startswith("前"):
            tip = (
                f"不含最新交易日的前N日中，板块下跌日的个股排名{agg or '中位数'}"
                f"（越小越抗跌）"
            )
        elif col_key.endswith("日跌中幅") and col_key.startswith("前"):
            tip = (
                f"同上跌日窗口：个股日涨跌幅的{agg or '中位数'}（越高越抗跌）"
            )
        th_bits.append(
            f"<th class='{classes}' data-col=\"{html.escape(col_key)}\" title='{html.escape(tip)}'>"
            f"{html.escape(lab)}{arrow}</th>"
        )
    thead = "<tr>" + "".join(th_bits) + "</tr>"

    body_rows: list[str] = []
    for i in range(len(show)):
        r = show.iloc[i]
        name = str(r.get("名称", "") or "")
        code = str(r.get("代码", "") or "")
        sel = " sel" if highlight and name == highlight else ""
        weak = " weak" if code in weak_codes else ""
        places = place_by_code.get(code, {})
        pct_cls, pct_txt = _fmt_pct(
            r.get("当日涨跌幅%"), place=places.get("当日涨跌幅%"),
        )
        yret_cls, yret_txt = _fmt_pct(
            r.get("昨日涨跌幅%"), place=places.get("昨日涨跌幅%"),
        )
        ret_cells = []
        for w in show_prior_ret:
            col_ret = f"前{w}日涨跌幅%"
            tip_ret = f"不含最新日的前{w}个交易日累计涨跌幅；括号为板块内名次"
            cls_rt, txt_rt = _fmt_pct(r.get(col_ret), place=places.get(col_ret))
            if not red_up:
                flip = {"up": "dn", "dn": "up"}
                cls_rt = flip.get(cls_rt, cls_rt)
            ret_cells.append(f"<td class='{cls_rt}' title='{tip_ret}'>{txt_rt}</td>")
        near_ret_cells = []
        for w in show_near_ret:
            col_nr = f"近{w}日涨跌幅%"
            tip_nr = f"含最新日的近{w}个交易日累计涨跌幅；括号为板块内名次"
            cls_nr, txt_nr = _fmt_pct(r.get(col_nr), place=places.get(col_nr))
            if not red_up:
                flip = {"up": "dn", "dn": "up"}
                cls_nr = flip.get(cls_nr, cls_nr)
            near_ret_cells.append(f"<td class='{cls_nr}' title='{tip_nr}'>{txt_nr}</td>")
        if not red_up:
            flip = {"up": "dn", "dn": "up"}
            pct_cls = flip.get(pct_cls, pct_cls)
            yret_cls = flip.get(yret_cls, yret_cls)
        rank_cells = []
        for w in (3, 5, 10, 20, 30, 60, 100):
            col_r = f"{w}日均排名"
            cls_r, txt_r = _fmt_rank(r.get(col_r), places.get(col_r))
            rank_cells.append(
                f"<td class='{cls_r}' title='板块内近{w}日日涨跌幅排名聚合，越小越强"
                f"；括号为板块内名次'>{txt_r}</td>"
            )
        med_cells = []
        for w in show_prior_med:
            col_m = f"前{w}日中位"
            tip_m = (
                f"不含最新日的前{w}日板块内排名{agg or '聚合'}，越小越强"
                f"（跟随排名聚合：{agg or '平均'}）；括号为板块内名次"
            )
            cls_m, txt_m = _fmt_rank(r.get(col_m), places.get(col_m))
            med_cells.append(f"<td class='{cls_m}' title='{tip_m}'>{txt_m}</td>")
        def _fmt_score(v, place: int | None = None) -> str:
            if v is None or (isinstance(v, float) and pd.isna(v)):
                return "--"
            try:
                txt = f"{float(v):.1f}"
            except (TypeError, ValueError):
                return "--"
            if place is not None and place > 0:
                txt = f'{txt}<span class="place">({int(place)})</span>'
            return txt
        combo_cells = [
            (
                f"<td title='前3日涨跌幅板块内得分：跌越多分越高；括号为板块内名次'>"
                f"{_fmt_score(r.get('前3日涨幅得分'), places.get('前3日涨幅得分'))}</td>"
            ),
            (
                f"<td title='昨日涨跌幅板块内得分：跌越多分越高；括号为板块内名次'>"
                f"{_fmt_score(r.get('前日涨跌幅得分'), places.get('前日涨跌幅得分'))}</td>"
            ),
            (
                f"<td title='跌幅得分 − 前3日{prior_rank_tag}，"
                f"{prior_rank_tag}越低综合越高；括号为板块内名次'>"
                f"{_fmt_score(r.get('前3日综合分'), places.get('前3日综合分'))}</td>"
            ),
            (
                f"<td title='前3日跌幅得分 − 前日涨跌幅得分；括号为板块内名次'>"
                f"{_fmt_score(r.get('前3日综合2'), places.get('前3日综合2'))}</td>"
            ),
            (
                f"<td title='近5日与板块同涨同跌占比；括号为板块内名次'>"
                f"{_fmt_score(r.get('5日板块相似%'), places.get('5日板块相似%'))}</td>"
            ),
            (
                f"<td title='近10日与板块同涨同跌占比；括号为板块内名次'>"
                f"{_fmt_score(r.get('10日板块相似%'), places.get('10日板块相似%'))}</td>"
            ),
            (
                f"<td title='近100日与板块同涨同跌占比；括号为板块内名次'>"
                f"{_fmt_score(r.get('100日板块相似%'), places.get('100日板块相似%'))}</td>"
            ),
        ]
        up_cls, up_txt = _fmt_rank(r.get("涨日均排名"), places.get("涨日均排名"))
        dn_cls, dn_txt = _fmt_rank(r.get("跌日均排名"), places.get("跌日均排名"))
        dn_win_cells = []
        for col_dn, tip_dn in (
            ("跌5日均排名", "近5日板块下跌日排名聚合，越小越抗跌；括号为板块内名次"),
            ("跌10日均排名", "近10日板块下跌日排名聚合，越小越抗跌；括号为板块内名次"),
            ("跌20日均排名", "近20日板块下跌日排名聚合，越小越抗跌；括号为板块内名次"),
            ("跌自定均排名", f"近{int(down_custom)}日板块下跌日排名聚合，越小越抗跌；括号为板块内名次"),
        ):
            cls_d, txt_d = _fmt_rank(r.get(col_dn), places.get(col_dn))
            dn_win_cells.append(f"<td class='{cls_d}' title='{tip_dn}'>{txt_d}</td>")
        prior_dn_rank_cells = []
        prior_dn_pct_cells = []
        for w in show_prior:
            col_pd = f"前{w}日跌中位"
            tip_pd = (
                f"不含最新日的前{w}日中板块下跌日排名{agg or '中位数'}，越小越抗跌"
                f"；括号为板块内名次"
            )
            cls_p, txt_p = _fmt_rank(r.get(col_pd), places.get(col_pd))
            prior_dn_rank_cells.append(f"<td class='{cls_p}' title='{tip_pd}'>{txt_p}</td>")
            col_pp = f"前{w}日跌中幅"
            tip_pp = (
                f"不含最新日的前{w}日中板块下跌日涨跌幅{agg or '中位数'}，越高越抗跌"
                f"；括号为板块内名次"
            )
            cls_pp, txt_pp = _fmt_pct(r.get(col_pp), place=places.get(col_pp))
            if not red_up:
                flip = {"up": "dn", "dn": "up"}
                cls_pp = flip.get(cls_pp, cls_pp)
            prior_dn_pct_cells.append(f"<td class='{cls_pp}' title='{tip_pp}'>{txt_pp}</td>")
        pe = r.get("市盈率")
        pe_txt = "--" if pe is None or (isinstance(pe, float) and pd.isna(pe)) else f"{float(pe):.2f}"
        turn = r.get("换手率%")
        turn_txt = "--" if turn is None or (isinstance(turn, float) and pd.isna(turn)) else f"{float(turn):.2f}"
        vr = r.get("量比")
        vr_txt = "--" if vr is None or (isinstance(vr, float) and pd.isna(vr)) else f"{float(vr):.2f}"
        esc_name = html.escape(name)
        tds = [
            f"<td class=n>{i + 1}</td>",
            f"<td class='l code'>{html.escape(code)}</td>",
            f"<td class='l name' data-n=\"{esc_name}\">{esc_name}</td>",
            f"<td class='{pct_cls}'>{pct_txt}</td>",
            f"<td class='{yret_cls}' title='上一交易日涨跌幅'>{yret_txt}</td>",
            *ret_cells,
            *near_ret_cells,
            f"<td>{pe_txt}</td>",
            f"<td>{turn_txt}</td>",
            f"<td>{vr_txt}</td>",
            *rank_cells,
            *med_cells,
            *combo_cells,
            f"<td class='{up_cls}' title='近{int(regime_lookback)}日板块上涨日：个股板块内排名聚合，越小越强'>{up_txt}</td>",
            f"<td class='{dn_cls}' title='近{int(regime_lookback)}日板块下跌日：个股板块内排名聚合，越小越抗跌'>{dn_txt}</td>",
            *dn_win_cells,
            *prior_dn_rank_cells,
            *prior_dn_pct_cells,
        ]
        body_rows.append(
            f"<tr class='mb-row{sel}{weak}' data-n=\"{esc_name}\">"
            + "".join(tds) + "</tr>"
        )

    # 字号可编辑；zoom 整体再缩（Chrome/Edge 连带占位）
    wrap_style = f"font-size:{fp:.1f}px;zoom:{z:.3f};"
    return (
        f"<style>{MEMBERS_BOARD_CSS}</style>"
        f"<div class='mb-wrap' style=\"{wrap_style}\">{head}"
        f"<div class='mb-scroll'><table class='mb'><thead>{thead}</thead>"
        f"<tbody>{''.join(body_rows)}</tbody></table></div></div>"
    )


def sectors_board_html(
    df: pd.DataFrame,
    *,
    sort_by: str = "前3日综合分",
    ascending: bool = False,
    highlight: str | None = None,
    red_up: bool = True,
    zoom: float = 1.0,
    font_px: float = 15.0,
    asof_date: str | None = None,
    yday_date: str | None = None,
) -> str:
    """全板块筛选表 HTML（复用成分股表头色组 / 交互样式）。

    列：涨跌幅（当日/昨日/前N/近N）+ 均排名 + 前N中位 + 前3日跌幅得分/综合分。
    点击名称选板块。
    """
    title = "全板块筛选 · 前3日综合"
    if df is None or df.empty:
        return (
            f"<style>{MEMBERS_BOARD_CSS}</style>"
            f"<div class='mb-wrap'><div class='mb-head'><div class='mb-title'>"
            f"{html.escape(title)} <span>暂无数据</span></div></div></div>"
        )

    show = df.copy()
    sort_col = sort_by if sort_by in show.columns else "前3日综合分"
    if sort_col not in show.columns:
        sort_col = "当日涨跌幅%" if "当日涨跌幅%" in show.columns else show.columns[0]
    show = show.sort_values(sort_col, ascending=ascending, na_position="last")

    z = max(0.7, min(float(zoom or 1.0), 1.6))
    fp = max(11.0, min(float(font_px or 15.0), 22.0))
    day_lab = f"当日({asof_date[5:]})" if asof_date and len(asof_date) >= 10 else "当日涨跌幅"
    yret_lab = f"昨日({yday_date[5:]})" if yday_date and len(yday_date) >= 10 else "昨日涨跌幅"

    near_ws = [2, 3, 5, 10]
    med_ws = [3, 5, 10, 30]
    avg_ws = [3, 5, 10, 20]

    cols: list[tuple[str, str, str | None]] = [
        ("#", "n", None),
        ("代码", "l", "代码"),
        ("名称", "l", "名称"),
        (day_lab, "", "当日涨跌幅%"),
        (yret_lab, "", "昨日涨跌幅%"),
        ("前2日涨跌幅", "", "2日涨跌幅%"),
        ("前3日涨跌幅", "", "3日涨跌幅%"),
        ("前5日涨跌幅", "", "五日涨跌幅%"),
        ("前10日涨跌幅", "", "十日涨跌幅%"),
    ]
    for w in near_ws:
        cols.append((f"近{w}日涨跌幅", "", f"近{w}日涨跌幅%"))
    for w in avg_ws:
        cols.append((f"{w}日均排名", "", f"{w}日均排名"))
    for w in med_ws:
        cols.append((f"前{w}日中位", "", f"前{w}日中位"))
    cols.append(("前3日跌幅得分", "", "前3日涨幅得分"))
    cols.append(("前3日综合分", "", "前3日综合分"))

    th_bits: list[str] = []
    for lab, cls, col_key in cols:
        grp = _mb_th_group(col_key)
        if not col_key:
            th_bits.append(f"<th class='{cls} {grp}'>{html.escape(lab)}</th>")
            continue
        active = col_key == sort_col
        arrow = ""
        if active:
            arrow = f"<span class='arrow'>{'▲' if ascending else '▼'}</span>"
        classes = f"{cls} {grp} sortable" + (" active" if active else "")
        tip = "点击排序，再点切换升降序 · 拖拽可调列序"
        if col_key == "当日涨跌幅%":
            tip = f"最新交易日涨跌幅（{asof_date}）" if asof_date else "最新交易日涨跌幅"
        elif col_key == "昨日涨跌幅%":
            tip = f"上一交易日涨跌幅（{yday_date}）" if yday_date else "上一交易日涨跌幅"
        elif col_key in ("2日涨跌幅%", "3日涨跌幅%", "五日涨跌幅%", "十日涨跌幅%"):
            tip = "不含最新交易日的前 N 日累计涨跌幅"
        elif col_key.startswith("近") and col_key.endswith("日涨跌幅%"):
            tip = "含最新交易日的近 N 日累计涨跌幅"
        elif col_key.endswith("日均排名"):
            tip = "全市场日涨跌幅排名均值（1=最强），越小越强"
        elif col_key.endswith("日中位") and col_key.startswith("前"):
            tip = "不含最新日的前N日全市场日排名中位数（越小股性越好）"
        elif col_key == "前3日涨幅得分":
            tip = "前3日涨跌幅全市场得分：跌得越多分越高"
        elif col_key == "前3日综合分":
            tip = "前3日跌幅得分 − 前3日中位；越高越好（跌多且股性好）"
        th_bits.append(
            f"<th class='{classes}' data-col=\"{html.escape(col_key)}\" title='{html.escape(tip)}'>"
            f"{html.escape(lab)}{arrow}</th>"
        )
    thead = "<tr>" + "".join(th_bits) + "</tr>"

    # 全板块表：计算列括号名次（按名称索引）
    place_by_name: dict[str, dict[str, int]] = {}
    hi_cols = [
        "当日涨跌幅%", "昨日涨跌幅%",
        "2日涨跌幅%", "3日涨跌幅%", "五日涨跌幅%", "十日涨跌幅%",
        *[f"近{w}日涨跌幅%" for w in near_ws],
        "前3日涨幅得分", "前3日综合分",
    ]
    lo_cols = [
        *[f"{w}日均排名" for w in avg_ws],
        *[f"前{w}日中位" for w in med_ws],
    ]
    for col in hi_cols:
        if col not in show.columns:
            continue
        ranked = pd.to_numeric(show[col], errors="coerce").rank(method="min", ascending=False)
        for nm, pl in zip(show["名称"].astype(str), ranked):
            if pd.isna(pl):
                continue
            place_by_name.setdefault(str(nm), {})[col] = int(pl)
    for col in lo_cols:
        if col not in show.columns:
            continue
        ranked = pd.to_numeric(show[col], errors="coerce").rank(method="min", ascending=True)
        for nm, pl in zip(show["名称"].astype(str), ranked):
            if pd.isna(pl):
                continue
            place_by_name.setdefault(str(nm), {})[col] = int(pl)

    def _fmt_score(v, place: int | None = None) -> str:
        if v is None or (isinstance(v, float) and pd.isna(v)):
            return "--"
        try:
            txt = f"{float(v):.1f}"
        except (TypeError, ValueError):
            return "--"
        if place is not None and place > 0:
            txt = f'{txt}<span class="place">({int(place)})</span>'
        return txt

    body_rows: list[str] = []
    for i in range(len(show)):
        r = show.iloc[i]
        name = str(r.get("名称", "") or "")
        code = str(r.get("代码", "") or "")
        places = place_by_name.get(name, {})
        sel = " sel" if highlight and name == highlight else ""
        pct_cls, pct_txt = _fmt_pct(r.get("当日涨跌幅%"), place=places.get("当日涨跌幅%"))
        yret_cls, yret_txt = _fmt_pct(r.get("昨日涨跌幅%"), place=places.get("昨日涨跌幅%"))
        if not red_up:
            flip = {"up": "dn", "dn": "up"}
            pct_cls = flip.get(pct_cls, pct_cls)
            yret_cls = flip.get(yret_cls, yret_cls)

        ret_cells = []
        for col_ret in ("2日涨跌幅%", "3日涨跌幅%", "五日涨跌幅%", "十日涨跌幅%"):
            cls_rt, txt_rt = _fmt_pct(r.get(col_ret), place=places.get(col_ret))
            if not red_up:
                flip = {"up": "dn", "dn": "up"}
                cls_rt = flip.get(cls_rt, cls_rt)
            ret_cells.append(f"<td class='{cls_rt}'>{txt_rt}</td>")

        near_cells = []
        for w in near_ws:
            col_n = f"近{w}日涨跌幅%"
            cls_n, txt_n = _fmt_pct(r.get(col_n), place=places.get(col_n))
            if not red_up:
                flip = {"up": "dn", "dn": "up"}
                cls_n = flip.get(cls_n, cls_n)
            near_cells.append(f"<td class='{cls_n}'>{txt_n}</td>")

        rank_cells = []
        for w in avg_ws:
            col_r = f"{w}日均排名"
            cls_r, txt_r = _fmt_rank(r.get(col_r), places.get(col_r))
            rank_cells.append(f"<td class='{cls_r}'>{txt_r}</td>")

        med_cells = []
        for w in med_ws:
            col_m = f"前{w}日中位"
            cls_m, txt_m = _fmt_rank(r.get(col_m), places.get(col_m))
            med_cells.append(f"<td class='{cls_m}'>{txt_m}</td>")

        combo_cells = [
            (
                f"<td title='跌越多分越高'>"
                f"{_fmt_score(r.get('前3日涨幅得分'), places.get('前3日涨幅得分'))}</td>"
            ),
            (
                f"<td title='得分−中位，越高越好'>"
                f"{_fmt_score(r.get('前3日综合分'), places.get('前3日综合分'))}</td>"
            ),
        ]

        esc_name = html.escape(name)
        tds = [
            f"<td class=n>{i + 1}</td>",
            f"<td class='l code'>{html.escape(code)}</td>",
            f"<td class='l name' data-n=\"{esc_name}\">{esc_name}</td>",
            f"<td class='{pct_cls}'>{pct_txt}</td>",
            f"<td class='{yret_cls}'>{yret_txt}</td>",
            *ret_cells,
            *near_cells,
            *rank_cells,
            *med_cells,
            *combo_cells,
        ]
        body_rows.append(f"<tr class='mb-row{sel}' data-n=\"{esc_name}\">" + "".join(tds) + "</tr>")

    n = len(show)
    asof_tip = f"截至 {asof_date}" if asof_date else ""
    head = (
        f"<div class='mb-head'><div class='mb-title'>{html.escape(title)}"
        f"<span>{n} 个板块 · 跌幅得分−中位 · 点名称选板块 · {html.escape(asof_tip)}</span>"
        f"</div>"
        f"<div class='mb-stats'>"
        f"<span>口径：前3日跌越多得分越高；前3日中位越小股性越好；"
        f"<b>综合分 = 得分 − 中位</b>（越高优先）</span>"
        f"</div></div>"
    )
    wrap_style = f"font-size:{fp:.1f}px;zoom:{z:.3f};"
    return (
        f"<style>{MEMBERS_BOARD_CSS}</style>"
        f"<div class='mb-wrap' style=\"{wrap_style}\">{head}"
        f"<div class='mb-scroll'><table class='mb'><thead>{thead}</thead>"
        f"<tbody>{''.join(body_rows)}</tbody></table></div></div>"
    )
