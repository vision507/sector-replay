"""Selected-sector K-line chart (Plotly)."""
from __future__ import annotations

import pandas as pd
import plotly.graph_objects as go
from plotly.subplots import make_subplots


def ohlc_candles(
    ohlc: pd.DataFrame,
    end: pd.Timestamp | None,
    bars: int,
    calendar: pd.DatetimeIndex | None = None,
    include_date: pd.Timestamp | str | None = None,
) -> tuple[pd.DataFrame, list[str], int]:
    """Prep OHLC frame for ``candle_figure`` (last ``bars`` sessions up to ``end``)."""
    if ohlc is None or ohlc.empty:
        return pd.DataFrame(), [], 0
    s = ohlc.copy()
    s["date"] = pd.to_datetime(s["date"])
    s = s.sort_values("date").drop_duplicates("date")
    if end is not None:
        s = s[s["date"] <= pd.Timestamp(end)]
    if include_date is not None and not s.empty:
        mark = pd.Timestamp(include_date)
        after = int((s["date"] >= mark).sum())
        if after > bars:
            bars = min(after + 5, 500)
    s = s.tail(bars).set_index("date")
    if s.empty:
        return s.reset_index(), [], 0
    for col in ("open", "high", "low", "close"):
        if col not in s.columns:
            s[col] = pd.NA
    if "volume" not in s.columns:
        s["volume"] = pd.NA
    est = s["open"].isna() & s["close"].notna()
    prev_close = s["close"].shift(1)
    s.loc[est, "open"] = prev_close[est].fillna(s.loc[est, "close"])
    s.loc[est, "high"] = s.loc[est, ["open", "close"]].max(axis=1)
    s.loc[est, "low"] = s.loc[est, ["open", "close"]].min(axis=1)
    s["est"] = est
    if "pct_change" not in s.columns:
        s["pct_change"] = s["close"].pct_change() * 100
    else:
        need = s["pct_change"].isna() & s["close"].notna()
        s.loc[need, "pct_change"] = s["close"].pct_change().mul(100)[need]
    s["ma5"] = s["close"].rolling(5).mean()
    s["ma20"] = s["close"].rolling(20).mean()
    missing: list[str] = []
    if calendar is not None and len(calendar):
        cal = calendar[(calendar >= s.index.min()) & (calendar <= s.index.max())]
        missing = [d.strftime("%Y-%m-%d") for d in cal if d not in s.index]
        s = s.reindex(s.index.union(cal))
    s.index.name = "date"
    return s.reset_index(), missing, int(est.sum())


def sector_candles(
    pct: pd.DataFrame,
    sector: str,
    end: pd.Timestamp | None,
    bars: int,
    calendar: pd.DatetimeIndex,
    include_date: pd.Timestamp | str | None = None,
) -> tuple[pd.DataFrame, list[str], int]:
    """Last `bars` sessions for one sector, aligned to the exchange calendar.

    Returns (frame, missing_days, estimated_count):
      - calendar days absent upstream become empty rows (a visible gap, not a silently skipped day);
      - close-only rows (filled from the 申万指数分析 API) get open = previous close and
        high/low = max/min(open, close) so they still draw as a candle; flagged in `est`.
      - if `include_date` falls before the default window, the window is extended so the
        marked date stays visible (capped at 500 bars).
    """
    s = pct[pct["name"] == sector].sort_values("date")
    return ohlc_candles(s, end, bars, calendar=calendar, include_date=include_date)


def _x_label(ts: pd.Timestamp | str) -> str:
    return pd.Timestamp(ts).strftime("%y-%m-%d")


def rebase_ohlc_to_pct(df: pd.DataFrame) -> pd.DataFrame:
    """以首根有效收盘价为 0%，OHLC/均线改为相对涨跌幅（%）。"""
    if df is None or df.empty or "close" not in df.columns:
        return df
    out = df.copy()
    base_s = out["close"].dropna()
    if base_s.empty:
        return out
    base = float(base_s.iloc[0])
    if base == 0 or pd.isna(base):
        return out
    for col in ("open", "high", "low", "close"):
        if col in out.columns:
            out[col] = (out[col].astype(float) / base - 1.0) * 100.0
    # 均线在相对坐标上重算，避免与价格均线混用
    if "close" in out.columns:
        out["ma5"] = out["close"].rolling(5).mean()
        out["ma20"] = out["close"].rolling(20).mean()
    out.attrs["rebased"] = True
    out.attrs["rebase_base"] = base
    return out


def candle_figure(
    df: pd.DataFrame,
    title: str,
    height: int,
    up_color: str,
    down_color: str,
    mark_date: str | None = None,
    visible_bars: int | None = None,
    y_title: str | None = None,
    zero_line: bool = False,
) -> go.Figure:
    # Category axis skips weekends/holidays; labels carry the year so a >1y span can't collide.
    if df is None or df.empty or "date" not in getattr(df, "columns", []):
        fig = go.Figure()
        fig.update_layout(height=height, title=title or "无K线数据", margin=dict(l=8, r=8, t=36, b=8))
        return fig
    x = pd.to_datetime(df["date"]).dt.strftime("%y-%m-%d")
    est = df["est"].fillna(False).astype(bool) if "est" in df.columns else pd.Series(False, index=df.index)
    day_pct = df["pct_change"] if "pct_change" in df.columns else pd.Series(pd.NA, index=df.index)
    rebased = bool(df.attrs.get("rebased")) or zero_line
    hover = []
    for d, e, p, o, h, l, c in zip(
        df["date"], est, day_pct,
        df["open"], df["high"], df["low"], df["close"],
    ):
        if pd.isna(c):
            hover.append(f"{d:%Y-%m-%d}<br>上游无数据")
            continue
        tag = " · 估算" if e else ""
        if rebased:
            day = f"日涨跌 {p:+.2f}%" if pd.notna(p) else "日涨跌 —"
            hover.append(
                f"{d:%Y-%m-%d}{tag}<br>相对 {float(c):+.2f}%"
                f"<br>开 {float(o):+.2f}% 高 {float(h):+.2f}% 低 {float(l):+.2f}%"
                f"<br>{day}"
            )
        else:
            hover.append(
                f"{d:%Y-%m-%d}{tag}<br>涨跌幅 {p:+.2f}%"
                if pd.notna(p) else f"{d:%Y-%m-%d}{tag}<br>涨跌幅 —"
            )
    # K 线占绝大部分画幅；成交量只留一条细带作对照
    fig = make_subplots(
        rows=2, cols=1, shared_xaxes=True,
        row_heights=[0.90, 0.10], vertical_spacing=0.015,
    )
    fig.add_trace(
        go.Candlestick(
            x=x, open=df["open"], high=df["high"], low=df["low"], close=df["close"], name="K线",
            increasing=dict(line=dict(color=up_color, width=1), fillcolor=up_color),
            decreasing=dict(line=dict(color=down_color, width=1), fillcolor=down_color),
            # hoverinfo=text suppresses the default 开/高/低/收 index readout.
            hovertext=hover, hoverinfo="text",
        ),
        1, 1,
    )
    for col, color in (("ma5", "#f0a500"), ("ma20", "#8e44ad")):
        if col not in df.columns:
            continue
        fig.add_trace(go.Scatter(x=x, y=df[col], name=col.upper(), line=dict(width=1, color=color),
                                 hoverinfo="skip", connectgaps=True), 1, 1)
    if "volume" in df.columns and df["volume"].notna().any():
        colors = [up_color if (c >= o) else down_color for o, c in zip(df["open"].fillna(0), df["close"].fillna(0))]
        fig.add_trace(go.Bar(x=x, y=df["volume"], marker_color=colors, marker_line_width=0, name="成交量",
                             hoverinfo="skip"), 2, 1)
    for i in df.index[df["close"].isna()]:
        fig.add_vrect(x0=i - 0.5, x1=i + 0.5, fillcolor="#999", opacity=0.18, line_width=0, row="all", col=1)

    mark_label = None
    labels = x.tolist()
    if mark_date:
        mark_ts = pd.Timestamp(mark_date)
        if (df["date"] == mark_ts).any():
            mark_label = _x_label(mark_ts)
            # add_vline + annotation breaks on category axes (int+str); use shapes instead.
            for xref, yref in (("x", "y domain"), ("x2", "y2 domain")):
                fig.add_shape(
                    type="line", xref=xref, yref=yref, x0=mark_label, x1=mark_label, y0=0, y1=1,
                    line=dict(color="#1f6fe5", width=2, dash="dash"),
                )
            fig.add_annotation(
                x=mark_label, xref="x", y=1.02, yref="y domain", yanchor="bottom",
                text=mark_ts.strftime("%m-%d"), showarrow=False,
                font=dict(color="#1f6fe5", size=11), bgcolor="rgba(255,255,255,0.7)",
            )

    if zero_line or rebased:
        fig.add_hline(y=0, line_width=1, line_dash="dot", line_color="#666", row=1, col=1)

    fig.update_xaxes(type="category", nticks=10, tickangle=-45, showgrid=False)
    fig.update_yaxes(
        title_text=y_title or "", row=1, col=1, ticksuffix="%" if rebased else "",
        automargin=True, fixedrange=False, zeroline=False,
    )
    # 成交量轴极简：无标题、无刻度，细带只作量能形态对照
    fig.update_yaxes(
        title_text="", showticklabels=False, showgrid=False, zeroline=False,
        automargin=False, row=2, col=1,
    )
    fig.update_layout(
        height=height, margin=dict(l=8, r=8, t=28, b=4), showlegend=False, title=title,
        title_font_size=14, title_y=0.98, title_pad=dict(t=2, b=0),
        # closest (not x unified): unified mode re-injects OHLC numbers beside our text.
        xaxis_rangeslider_visible=False, hovermode="closest", bargap=0.15, dragmode="pan",
    )
    # Zoom window: fewer visible bars => each candle draws wider. Center on mark date (or the end).
    span = visible_bars or 80
    left, right = 0, len(labels) - 1
    if len(labels) > span:
        if mark_label is not None:
            i = labels.index(mark_label)
        else:
            i = len(labels) - 1
        half = max(span // 2, 1)
        left = max(0, i - half)
        right = min(len(labels) - 1, left + span - 1)
        left = max(0, right - span + 1)
        fig.update_xaxes(range=[left - 0.5, right + 0.5])
    # 按当前可见窗口高低点收紧 Y 轴，减少上下空白
    _vis = df.iloc[left : right + 1]
    _hi = pd.to_numeric(_vis["high"], errors="coerce")
    _lo = pd.to_numeric(_vis["low"], errors="coerce")
    if _hi.notna().any() and _lo.notna().any():
        y_max, y_min = float(_hi.max()), float(_lo.min())
        pad = max((y_max - y_min) * 0.04, abs(y_max) * 0.002, 0.05)
        if zero_line or rebased:
            y_min = min(y_min, 0.0)
            y_max = max(y_max, 0.0)
        fig.update_yaxes(range=[y_min - pad, y_max + pad], row=1, col=1)
    return fig
