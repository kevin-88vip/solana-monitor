# -*- coding: utf-8 -*-
"""
UI 组件
=======
KPI、告警横幅、K 线图（EMA + 对称结构标注）、建议卡、检索信息卡等。
遵循深色金融风格，全部为纯 Streamlit / Plotly 实现。
"""
from __future__ import annotations

import html
from typing import Any, Dict, List, Optional

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from core import indicators
from core.telegram_notifier import fmt_num

EMAS = [(5, "#fbbf24"), (9, "#22d3ee"), (21, "#a78bfa"), (50, "#f472b6")]

ACTION_LABEL = {"buy": ("买入", "action-buy"), "watch": ("观察", "action-watch"),
                "sell": ("卖出/止盈", "action-sell"), "stop": ("止损/规避", "action-stop")}


# ---------------------------------------------------------------------------
# 基础面板 / KPI
# ---------------------------------------------------------------------------
def panel_open(title: str = "", key: str = "") -> None:
    style = " panel highlight" if key == "highlight" else ""
    st.markdown(f'<div class="panel{style}">', unsafe_allow_html=True)
    if title:
        st.markdown(f'<div class="section-title">{html.escape(title)}</div>', unsafe_allow_html=True)


def panel_close() -> None:
    st.markdown("</div>", unsafe_allow_html=True)


def kpi_grid(items: List[Dict[str, Any]]) -> None:
    """items: [{label, value, sub, cls}]"""
    htmls = []
    for it in items:
        cls = it.get("cls", "")
        sub = f'<div class="k-sub {cls or "dim"}">{it.get("sub", "")}</div>' if it.get("sub") else ""
        htmls.append(
            f'<div class="kpi"><div class="k-label">{html.escape(it.get("label", ""))}</div>'
            f'<div class="k-value {cls}">{html.escape(str(it.get("value", "—")))}</div>{sub}</div>'
        )
    st.markdown(f'<div class="kpi-grid">{"".join(htmls)}</div>', unsafe_allow_html=True)


def alert_banner(kind: str, title: str, sub: str = "") -> None:
    color = {"red": "red", "amber": "amber", "green": "green"}.get(kind, "amber")
    st.markdown(
        f'<div class="alert-banner {color}"><span class="tag">{html.escape(title)}</span>'
        f'{html.escape(sub)}</div>',
        unsafe_allow_html=True,
    )


# ---------------------------------------------------------------------------
# K 线图
# ---------------------------------------------------------------------------
def candlestick_chart(df: pd.DataFrame, title: str, structure: Optional[Dict[str, Any]] = None,
                      show_ema: bool = True, height: int = 430) -> go.Figure:
    fig = go.Figure()
    fig.add_trace(go.Candlestick(
        x=pd.to_datetime(df["timestamp"], unit="s"),
        open=df["open"], high=df["high"], low=df["low"], close=df["close"],
        name="K线",
        increasing_line_color="#26a69a", increasing_fillcolor="#26a69a",
        decreasing_line_color="#ef5350", decreasing_fillcolor="#ef5350",
        line={"width": 1},
    ))
    # 成交量
    fig.add_trace(go.Bar(
        x=pd.to_datetime(df["timestamp"], unit="s"),
        y=df["volume"],
        name="成交量",
        marker_color=[("#26a69a" if c >= o else "#ef5350") for o, c in zip(df["open"], df["close"])],
        marker_opacity=0.45,
        yaxis="y2",
    ))

    if show_ema:
        for period, color in EMAS:
            if f"ema{period}" in df.columns:
                fig.add_trace(go.Scatter(
                    x=pd.to_datetime(df["timestamp"], unit="s"),
                    y=df[f"ema{period}"],
                    mode="lines", name=f"EMA{period}", line={"width": 1.1, "color": color},
                ))

    # 对称结构标注：支撑/阻力趋势线
    if structure:
        for line in structure.get("trendlines") or []:
            pts = line.get("points") or []
            if len(pts) >= 2:
                color = "#34d399" if line["type"] == "support" else "#fb7185"
                xs = pd.to_datetime([p[0] for p in pts], unit="s")
                ys = [p[1] for p in pts]
                fig.add_trace(go.Scatter(
                    x=xs, y=ys, mode="lines", name="支撑" if line["type"] == "support" else "阻力",
                    line={"width": 1.4, "dash": "dash", "color": color}, opacity=0.9,
                ))
        if structure.get("pattern") in ("symmetrical_triangle", "squeeze", "triangle"):
            fig.add_annotation(
                x=0.015, y=1.04, xref="paper", yref="paper", showarrow=False,
                text=f"📐 {structure.get('pattern')} · 对称度 {structure.get('symmetry_score', 0):.2f}",
                font={"size": 12, "color": "#22d3ee"},
            )

    fig.update_layout(
        title=f"<b>{html.escape(title)}</b>",
        height=height,
        template="plotly_dark",
        paper_bgcolor="rgba(0,0,0,0)",
        plot_bgcolor="rgba(16,24,40,0.55)",
        font={"color": "#cbd5e1"},
        xaxis_rangeslider_visible=False,
        margin={"l": 10, "r": 10, "t": 42, "b": 10},
        hovermode="x unified",
        legend={"orientation": "h", "y": 1.04, "x": 0.55, "font": {"size": 10}},
        yaxis={"title": None, "gridcolor": "rgba(148,163,184,0.18)", "zerolinecolor": "rgba(148,163,184,0.25)"},
        yaxis2={"overlaying": "y", "side": "right", "showgrid": False, "visible": False},
        uirevision="kline",
        hoverlabel={"bgcolor": "#1a2438", "bordercolor": "#2c4170", "font": {"color": "#e8eefb"}},
    )

    # 当前价参考虚线
    if df is not None and not df.empty and "close" in df.columns:
        last_close = float(df["close"].iloc[-1])
        x0 = pd.to_datetime(df["timestamp"].iloc[0], unit="s")
        x1 = pd.to_datetime(df["timestamp"].iloc[-1], unit="s")
        fig.add_trace(go.Scatter(
            x=[x0, x1], y=[last_close, last_close],
            mode="lines", name="现价",
            line={"width": 1, "dash": "dot", "color": "#a78bfa"}, opacity=0.8,
        ))
    return fig


def render_kline_selector(ohlcv_map: Dict[str, pd.DataFrame]) -> None:
    """周期选择 Tab，渲染当前周期的 K 线图。"""
    tf_list = [tf for tf in ["5m", "15m", "30m", "1h", "4h"] if tf in ohlcv_map and not ohlcv_map[tf].empty]
    if not tf_list:
        st.info("暂无 K 线数据（GeckoTerminal 可能未收录该池，或稍后重试）")
        return
    selection = st.radio("周期", tf_list, horizontal=True, label_visibility="collapsed",
                         key=f"tf_sel_{st.session_state.get('_tf_ctx', '')}")
    df = ohlcv_map.get(selection)
    if df is None or df.empty:
        return
    df = indicators.add_indicators(df)
    structure = indicators.detect_symmetry(df)
    fig = candlestick_chart(df, f"{selection}", structure)
    st.plotly_chart(fig, use_container_width=True, theme=None)

    # 量比 + 结构信息
    col1, col2, col3 = st.columns(3)
    label_map = {"5m": "5分钟", "15m": "15分钟", "30m": "30分钟", "1h": "1小时", "4h": "4小时"}
    col1.markdown(f"**当前成交量**\n\n{fmt_num(df['volume'].iloc[-1], 0)}")
    col2.markdown(f"**EMA 状态**\n\n{structure.get('ema_state', '—')} · {structure.get('trend', '')}")
    col3.markdown(f"**结构**\n\n{structure.get('pattern', 'none')} — {structure.get('description', '')}")
    if structure.get("support_price") and structure.get("resistance_price"):
        st.markdown(
            f"<div class='foot-note'>支撑 ≈ {fmt_num(structure['support_price'])} · "
            f"阻力 ≈ {fmt_num(structure['resistance_price'])}</div>",
            unsafe_allow_html=True,
        )


# ---------------------------------------------------------------------------
# 自动检索信息卡
# ---------------------------------------------------------------------------
def render_research(research: Dict[str, Any], symbol: str) -> None:
    off = research.get("official") or {}
    kols = research.get("kols") or []
    whales = research.get("whales") or []
    flags = research.get("insider_flags") or []
    news = research.get("news") or []

    c1, c2 = st.columns(2)
    with c1:
        st.markdown("**🎯 项目方账号**")
        if off.get("twitter"):
            for u in off["twitter"][:3]:
                st.markdown(f"- [X: {u.split('/')[-1] or u}]({u})")
        else:
            st.markdown("- 未发现官方 X（可复制合约到 DexScreener 人工核对）")
        if off.get("websites"):
            st.markdown(f"- [官网]({off['websites'][0]})")
        if off.get("telegram"):
            st.markdown(f"- [Telegram]({off['telegram'][0]})")
        if off.get("description"):
            st.markdown(f"<div class='foot-note'>{html.escape(off['description'][:200])}</div>",
                        unsafe_allow_html=True)
    with c2:
        st.markdown("**🐋 大户 / 聪明钱**")
        if whales:
            top = whales[:4]
            for h in top:
                addr = h["address"][:10] + "…"
                st.markdown(f"- `{addr}` 持仓 {fmt_num(h.get('amount'), 2)}（{h.get('pct', 0):.1f}%）")
            if research.get("concentration_top10") is not None and research.get("holder_count"):
                st.markdown(f"<div class='foot-note'>持有人总数 ≈ {research['holder_count']:,.0f}，前10集中度 {research['concentration_top10']:.0f}%</div>", unsafe_allow_html=True)
        else:
            st.markdown("- 链上大户数据暂不可用（RPC 限流或新币未上链确认）")

    st.markdown("**📣 近期提及的 KOL（按提及次数初筛）**")
    if kols:
        for k in kols[:3]:
            mentions = k.get("mentions") or []
            first = mentions[0] if mentions else {}
            st.markdown(f"- [@{k['handle']}]({k.get('profile_url', '')}) · 提及 {k['mention_count']} 次 · 例证来源：{first.get('source', '')}")
    else:
        st.markdown("- 暂未通过公开检索发现知名 KOL 提及（可手动关注相关行情）")

    st.markdown("**🚨 疑似庄家 / 做市特征（启发式）**")
    if flags:
        for f in flags[:3]:
            emoji = "🔴" if f.get("level") == "high" else "🟡"
            st.markdown(f"- {emoji} {f.get('text', '')}")
    else:
        st.markdown("- 未触发明显控盘特征标记")

    if news:
        with st.expander(f"近期相关报道（{len(news)} 条）"):
            for n in news[:6]:
                st.markdown(f"- [{n.get('title', '')}]({n.get('link', '')}) <span class='dim'>· {n.get('source', '')}</span>",
                            unsafe_allow_html=True)
    st.markdown(f"<div class='foot-note'>数据来源：DexScreener / Google News / Solana RPC · 自动检索于 {research.get('retrieved_at', '') and '刚刚'}</div>", unsafe_allow_html=True)


# ---------------------------------------------------------------------------
# AI 建议卡
# ---------------------------------------------------------------------------
def render_advice(advice: Dict[str, Any], snapshot: Dict[str, Any]) -> None:
    if not advice:
        st.info("尚未生成建议")
        return
    action = advice.get("action", "watch")
    label, cls = ACTION_LABEL.get(action, ("观察", "action-watch"))
    confidence = float(advice.get("confidence") or 0)
    priority = int(advice.get("priority") or 3)
    backend = "AI 大模型研判" if advice.get("source") == "llm" else "规则引擎基线"
    if advice.get("backend"):
        backend += " · " + str(advice["backend"])

    st.markdown(
        f'<div class="section-title">AI 综合研判建议 <span class="foot-note">({html.escape(backend)})</span></div>',
        unsafe_allow_html=True,
    )
    st.markdown(
        f'<span class="action-badge {cls}">{html.escape(label)}</span>'
        f'<span style="margin-left:12px;font-size:.9rem;">优先级：{"⭐"*priority}</span>'
        f'<span style="margin-left:12px;font-size:.9rem;">信心度：{confidence*100:.0f}%</span>',
        unsafe_allow_html=True,
    )

    entry = advice.get("entry")
    tp = advice.get("take_profit")
    sl = advice.get("stop_loss")
    if entry or tp or sl:
        st.markdown(
            f'<div class="lv-grid">'
            f'<div class="lv"><div class="lv-label">建议入场</div><div class="lv-val">{fmt_num(entry) if entry else "—"}</div></div>'
            f'<div class="lv"><div class="lv-label">止盈目标</div><div class="lv-val" style="color:#34d399">{fmt_num(tp) if tp else "—"}</div></div>'
            f'<div class="lv"><div class="lv-label">止损点位</div><div class="lv-val" style="color:#fb7185">{fmt_num(sl) if sl else "—"}</div></div>'
            f'</div>',
            unsafe_allow_html=True,
        )
    st.markdown(f"**理由**：{advice.get('reason', '')}")
    if advice.get("strategy"):
        st.markdown(f"**策略**：{advice.get('strategy', '')}")
    st.markdown(f"<div class='foot-note'>风险提示：Meme/新币波动极大，以上为 AI 辅助研判，不构成投资建议，务必自行控制仓位。</div>",
                unsafe_allow_html=True)