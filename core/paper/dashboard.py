"""真实数据大屏 —— 按 index.html 静态大屏布局，但全部由真实数据源驱动。

数据源：
- 账户/持仓/交易/决策/日志：Supabase（云端持久化）
- 候选与实时价格：Jupiter + DexScreener（scanner.fetch_*）
- BTC/ETH/SOL 大盘：CoinGecko 免费公开接口（sparkline 7d）

原则：任何拿不到真实数据的模块显示「暂无数据/待接入」，绝不伪造数值。
"""
from __future__ import annotations

import hashlib
import math
import os
from datetime import datetime, timezone, timedelta
from typing import Any, Dict, List, Optional

import httpx
import streamlit as st

try:
    import plotly.graph_objects as go
    HAS_PLOTLY = True
except Exception:  # pragma: no cover
    HAS_PLOTLY = False

from core.paper.storage import PaperStorage
from core.paper.scanner import fetch_sol_price, fetch_token_price

BEIJING_TZ = timezone(timedelta(hours=8))

COINGECKO_MARKETS_URL = (
    "https://api.coingecko.com/api/v3/coins/markets"
    "?vs_currency=usd&ids=bitcoin,ethereum,solana"
    "&sparkline=true&price_change_percentage=24h"
)

DECISION_LABELS = ("buy", "hold", "observe", "avoid", "unknown")


def _now_bj() -> str:
    return datetime.now(BEIJING_TZ).strftime("%Y-%m-%d %H:%M:%S")


def _token_hash_angles(token: str) -> tuple:
    """稳定球面经纬度（仅作布局，不改变数据真实性）。"""
    h = hashlib.sha256(token.encode("utf-8")).digest()
    lat = (h[0] / 255.0 - 0.5) * math.pi
    lon = (h[1] / 255.0 - 0.5) * 2 * math.pi
    return lat, lon


def fetch_market_summary() -> List[Dict[str, Any]]:
    """CoinGecko 真实大盘行情：BTC/ETH/SOL 当前价、24h 涨跌、7 日价格序列。

    失败返回空列表（界面显示行情暂不可用，绝不伪造）。
    """
    try:
        resp = httpx.get(COINGECKO_MARKETS_URL, timeout=8,
                         headers={"Accept": "application/json"})
        if resp.status_code != 200:
            return []
        data = resp.json()
        if not isinstance(data, list):
            return []
        out = []
        for c in data:
            spark = (c.get("sparkline_in_7d") or {}).get("price") or []
            try:
                price = float(c.get("current_price") or 0)
            except Exception:
                price = 0.0
            try:
                change = float(c.get("price_change_percentage_24h") or 0)
            except Exception:
                change = 0.0
            out.append({
                "id": c.get("id") or "?",
                "symbol": (c.get("symbol") or "?").upper(),
                "price_usd": price,
                "change_24h": change,
                "spark": [float(x) for x in spark if isinstance(x, (int, float))],
            })
        return out
    except Exception:
        return []


def _decision_class(decision: str) -> str:
    d = (decision or "").strip().lower()
    for label in DECISION_LABELS:
        if d.startswith(label):
            return label
    return "unknown"


def build_dashboard_data() -> Dict[str, Any]:
    """一次性拉取大屏所需的全部真实数据。"""
    storage = PaperStorage()
    account = storage.get_account()
    positions = storage.open_positions() or []
    trades = storage.recent_trades(30) or []
    decisions = storage.recent_decisions(40) or []
    logs = storage.recent_logs(40) or []

    sol_price = fetch_sol_price()

    # 持仓实时估值（真实价格）
    held_usd = 0.0
    held_latest: Dict[str, Optional[float]] = {}
    for p in positions:
        latest = fetch_token_price(p.get("token_address") or "")
        held_latest[p.get("token_address") or ""] = latest
        if latest is not None:
            try:
                held_usd += float(p.get("quantity") or 0) * latest
            except Exception:
                pass

    # 决策分布（真实统计）
    dist = {label: 0 for label in DECISION_LABELS}
    for d in decisions:
        dist[_decision_class(d.get("decision") or "")] += 1

    market = fetch_market_summary()

    return {
        "account": account,
        "positions": positions,
        "trades": trades,
        "decisions": decisions,
        "logs": logs,
        "sol_price": sol_price,
        "held_usd": held_usd,
        "held_latest": held_latest,
        "decision_dist": dist,
        "market": market,
        "fetched_at": _now_bj(),
    }


def _render_kpi(data: Dict[str, Any]) -> None:
    acct = data["account"]
    sol = data["sol_price"]
    held_usd = data["held_usd"]

    if not acct:
        st.info("账户尚未初始化。请先在「💸 收益面板」点击「初始化并扫描交易一轮」创建 300 SOL 模拟资金账户。")
        return

    try:
        equity = float(acct.get("equity_usd") or 0)
        balance = float(acct.get("balance_usd") or 0)
        realized = float(acct.get("realized_pnl_usd") or 0)
        unreal = equity - balance
        pnl = realized + unreal
        initial = float(acct.get("initial_capital_usd") or 0)
        positions_count = int(acct.get("positions_count") or 0)
    except Exception:
        equity = balance = pnl = initial = unreal = 0.0
        positions_count = 0

    pct = (pnl / initial * 100) if initial else 0.0
    suffix = "SOL"
    if sol and sol > 0:
        equity_sol = equity / sol
        balance_sol = balance / sol
        held_sol = held_usd / sol
        pnl_sol = pnl / sol
    else:
        # 无实时 SOL 价时按 USD 显示，并明确标注
        equity_sol, balance_sol, held_sol, pnl_sol = equity, balance, held_usd, pnl
        suffix = "USD(SOL价暂缺)"

    c1, c2, c3, c4, c5 = st.columns(5)
    c1.metric("总资产", f"{equity_sol:,.2f} {suffix}", f"≈${equity:,.0f}")
    c2.metric("可用资金", f"{balance_sol:,.2f} {suffix}")
    c3.metric("持仓价值", f"{held_sol:,.2f} {suffix}", f"{positions_count}个持仓")
    c4.metric("盈亏", f"{pnl_sol:+,.2f} {suffix}", f"{pct:+.2f}%")
    c5.metric("持仓总数", f"{positions_count}", "上限10")


def _render_radar(data: Dict[str, Any]) -> None:
    dist = data["decision_dist"]
    if not HAS_PLOTLY:
        st.write("雷达图需要 plotly（跳过）")
        return
    labels = [l.upper() for l in DECISION_LABELS]
    values = [dist.get(l, 0) for l in DECISION_LABELS]
    if sum(values) == 0:
        st.caption("暂无决策样本，雷达待填充")
        st.progress(0, text="等待多智能体产出首个决策")
        return
    fig = go.Figure(go.Scatterpolar(
        r=values, theta=labels, fill="toself",
        marker=dict(color="#00e5ff"),
        line=dict(color="#00e5ff"),
    ))
    fig.update_layout(
        template="plotly_dark",
        margin=dict(l=40, r=40, t=20, b=20),
        height=220, paper_bgcolor="rgba(0,0,0,0)",
        polar=dict(bgcolor="rgba(0,0,0,0)"),
        showlegend=False,
    )
    st.plotly_chart(fig, use_container_width=True, config={"displayModeBar": False})
    st.caption(f"基于最近 {len(data['decisions'])} 条真实决策")


def _render_market(data: Dict[str, Any]) -> None:
    market = data["market"]
    if not market:
        st.warning("大盘行情暂不可用（CoinGecko 未返回），请稍后刷新重试")
        return
    for m in market:
        change = m.get("change_24h") or 0.0
        arrow = "▲" if change >= 0 else "▼"
        color = "#22c55e" if change >= 0 else "#ef4444"
        st.markdown(
            f"**{m.get('symbol')}**&nbsp;&nbsp; "
            f"${m.get('price_usd', 0):,.6f} &nbsp; "
            f"<span style='color:{color}'>{arrow} {change:+.2f}%</span>",
            unsafe_allow_html=True,
        )
        spark = m.get("spark") or []
        if HAS_PLOTLY and len(spark) >= 2:
            fig = go.Figure(go.Scatter(
                y=spark, mode="lines", line=dict(width=1.4, color="#22c55e" if change >= 0 else "#ef4444"),
            ))
            fig.update_layout(template="plotly_dark", height=70, margin=dict(l=0, r=0, t=0, b=0),
                              paper_bgcolor="rgba(0,0,0,0)", xaxis=dict(visible=False),
                              yaxis=dict(visible=False), showlegend=False)
            st.plotly_chart(fig, use_container_width=True, config={"displayModeBar": False})
    st.caption("7日走势 · CoinGecko 实时")


def _render_decision_globe(data: Dict[str, Any]) -> None:
    decisions = data["decisions"]
    if not HAS_PLOTLY:
        st.write("播放网络图需要 plotly（跳过）")
        return
    recent = decisions[:24]
    if not recent:
        st.info("尚未产生决策，中央大脑等待首个研判")
        return
    xs, ys, zs, texts, sizes, colors = [], [], [], [], [], []
    color_map = {"buy": "#22c55e", "hold": "#38bdf8", "observe": "#facc15",
                 "avoid": "#ef4444", "unknown": "#94a3b8"}
    for d in recent:
        token = d.get("token_address") or ""
        symbol = d.get("symbol") or (token[:6] + "…" if token else "?")
        lat, lon = _token_hash_angles(token or symbol)
        # 球面坐标
        r = 1.0
        x = r * math.cos(lat) * math.cos(lon)
        y = r * math.cos(lat) * math.sin(lon)
        z = r * math.sin(lat)
        try:
            conf = float(d.get("confidence") or 0.5)
        except Exception:
            conf = 0.5
        cls = _decision_class(d.get("decision") or "")
        xs.append(x); ys.append(y); zs.append(z)
        texts.append(symbol)
        sizes.append(8 + conf * 16)
        colors.append(color_map.get(cls, color_map["unknown"]))
    fig = go.Figure(go.Scatter3d(
        x=xs, y=ys, z=zs, mode="markers+text",
        text=texts, textposition="top center",
        marker=dict(size=sizes, color=colors, opacity=0.9),
    ))
    fig.update_layout(
        template="plotly_dark", height=320, margin=dict(l=0, r=0, t=0, b=0),
        scene=dict(xaxis=dict(visible=False), yaxis=dict(visible=False),
                   zaxis=dict(visible=False), bgcolor="rgba(0,0,0,0)"),
        showlegend=False,
    )
    st.plotly_chart(fig, use_container_width=True, config={"displayModeBar": False})
    st.caption("中央决策网络 · 节点=真实决策代币 │ 绿买/蓝持/黄观察/红规避")


def _render_positions(data: Dict[str, Any]) -> None:
    positions = data["positions"]
    held_latest = data["held_latest"]
    if not positions:
        st.info("暂无持仓")
        return
    rows = []
    for p in positions:
        token = p.get("token_address") or ""
        symbol = p.get("symbol") or (token[:6] + "…" if token else "?")
        entry = p.get("entry_price_usd")
        qty = p.get("quantity")
        latest = held_latest.get(token)
        try:
            entry_f = float(entry) if entry else None
            qty_f = float(qty) if qty else None
        except Exception:
            entry_f = qty_f = None
        pnl_txt = "实时价暂缺"
        if latest and entry_f:
            try:
                pnl_pct = (latest / entry_f - 1) * 100
                pnl_txt = f"{pnl_pct:+.1f}%"
            except Exception:
                pnl_txt = "—"
        rows.append({
            "symbol": symbol,
            "qty": f"{qty_f:.4f}" if qty_f is not None else "—",
            "entry": f"${entry_f:.8g}" if entry_f is not None else "—",
            "latest": f"${latest:.8g}" if latest else "—",
            "pnl": pnl_txt,
            "tp": p.get("take_profit_price"),
            "sl": p.get("stop_loss_price"),
        })
    st.dataframe(rows, use_container_width=True, hide_index=True)


def _render_logs(data: Dict[str, Any]) -> None:
    logs = data["logs"]
    if not logs:
        st.info("暂无执行日志")
        return
    lines = []
    for log in logs:
        t = (log.get("created_at") or "")[11:19] if log.get("created_at") else ""
        lv = (log.get("level") or "INFO").upper()
        mod = log.get("module") or ""
        msg = log.get("message") or ""
        color = {"ERROR": "red", "WARN": "orange", "SUCCESS": "green"}.get(lv, "gray")
        lines.append(f"`{t}` <span style='color:{color}'>{lv}</span> **{mod}** {msg}")
    st.markdown("<br>".join(lines[-25:]), unsafe_allow_html=True)


def _render_tg_status() -> None:
    bot = os.getenv("TELEGRAM_BOT_TOKEN", "")
    chat = os.getenv("TELEGRAM_CHAT_ID", "")
    if bot and chat:
        st.success("TG 推送已配置（买卖/止盈止损将自动推送）")
    else:
        st.warning("TG 推送未配置（TELEGRAM_BOT_TOKEN / CHAT_ID）")


def _render_archive(data: Dict[str, Any]) -> None:
    decisions = data["decisions"]
    if not decisions:
        st.info("答案归档为空，等待研判")
        return
    for d in decisions[:12]:
        t = (d.get("created_at") or "")[11:19] if d.get("created_at") else ""
        dec = d.get("decision") or ""
        symbol = d.get("symbol") or (d.get("token_address") or "")[:6]
        reason = (d.get("reason") or "")[:90]
        score = d.get("score")
        conf = d.get("confidence")
        try:
            score_txt = f"分 {float(score):.2f}" if score is not None else ""
        except Exception:
            score_txt = ""
        try:
            conf_txt = f"置信 {float(conf):.0%}" if conf is not None else ""
        except Exception:
            conf_txt = ""
        color = {"buy": "#22c55e", "hold": "#38bdf8", "observe": "#facc15",
                 "avoid": "#ef4444"}.get(_decision_class(dec), "#94a3b8")
        st.markdown(
            f"`{t}` <span style='color:{color}'>**{dec.upper()}**</span> **{symbol}** "
            f"{score_txt} {conf_txt}<br><small style='color:#888'>{reason}</small>",
            unsafe_allow_html=True,
        )


def _render_standby_modules() -> None:
    """大屏中暂无真实数据源的模块，如实标注待接入（绝不伪造）。"""
    st.markdown("**主动监控（待接入）**")
    st.caption("巨鲸钱包 / 开发者钱包 / 狙击钱包 / 交易所流入：需要链上 API Key 后接入")
    st.markdown("**链上安全检测（待接入）**")
    st.caption("套娃检测 / 流动性锁定 / 集中度 / 持有人数 / 刷量识别：接入 Birdeye/Helius 后启用")


def render_real_dashboard(settings=None) -> None:
    st.markdown("## Solana 一级市场监控台")
    st.caption("新币/Meme·自动检索·AI研判·Telegram推送 · **真实数据驱动**（资金为 300 SOL 模拟记账）")

    data = build_dashboard_data()

    right_col, tg_col = st.columns([1, 1])
    right_col.markdown(f"**北京时间 {data['fetched_at']}**")
    tg_col.markdown("**TG：** " + ("已配置" if (os.getenv("TELEGRAM_BOT_TOKEN") and os.getenv("TELEGRAM_CHAT_ID")) else "未配置"))

    _render_kpi(data)
    st.divider()

    col_l, col_m, col_r = st.columns([1, 1.35, 1])
    with col_l:
        st.markdown("### 🛰 扫描雷达")
        _render_radar(data)
        st.markdown("### 📈 市场检测")
        _render_market(data)
    with col_m:
        st.markdown("### 🌐 中央决策网络")
        _render_decision_globe(data)
        st.markdown("### 🗂 答案归档")
        _render_archive(data)
    with col_r:
        st.markdown("### 💼 持仓列表")
        _render_positions(data)
        st.markdown("### 📋 执行日志")
        _render_logs(data)
        st.markdown("### 🛡 待接入监控")
        _render_standby_modules()

    st.divider()
    c1, c2, c3 = st.columns(3)
    with c1:
        st.markdown("### 💸 最近交易")
        trades = data["trades"]
        if trades:
            rows = []
            for t in trades:
                rows.append({
                    "时间": (t.get("created_at") or "")[11:19] if t.get("created_at") else "",
                    "方向": t.get("side") or "",
                    "代币": t.get("symbol") or (t.get("token_address") or "")[:6],
                    "数量": t.get("quantity"),
                    "价格": t.get("price_usd"),
                    "金额USD": t.get("amount_usd"),
                })
            st.dataframe(rows[:10], use_container_width=True, hide_index=True)
        else:
            st.info("暂无交易")
    with c2:
        st.markdown("### 📣 TG 推送状态")
        _render_tg_status()
    with c3:
        st.markdown("### ⚙️ 运行说明")
        st.caption(
            "候选：Jupiter 新币/热门 → DexScreener 实时价 → 多智能体研判（RECON/RESEARCH/CHART/BRAIN）"
            "→ 300 SOL 模拟资金买入/止盈止损。所有数据真实，仅资金记账为模拟。"
        )