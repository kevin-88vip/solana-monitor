# -*- coding: utf-8 -*-
"""
Solana 一级市场监控与决策平台 — Streamlit 主入口
===============================================
运行：streamlit run app.py

界面布局：
- 左侧：添加/管理币种（仅需 Solana 合约地址）、刷新频率、推送开关、设置
- 主区：BTC 大盘仪表盘 + 政策消息 + 每个币种的详细卡片（K线/量能/对称结构/AI建议/自动检索）
"""
from __future__ import annotations

import os
import time
from typing import Any, Dict, List

import pandas as pd
import streamlit as st
from streamlit_autorefresh import st_autorefresh

from config.settings import Settings, get_settings, reload_settings
from core import engine, storage
from ui import components, theme

# ---------------------------------------------------------------------------
# 工具函数（必须放在主流程之前定义）
# ---------------------------------------------------------------------------
BASE58_CHARS = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"


def html_esc(s: Any) -> str:
    import html as _html
    return _html.escape(str(s))


def fmt_money(v: Any, digits: int = 2) -> str:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return "—"
    if f == 0:
        return "0"
    if f >= 1_000_000_000:
        return f"${f/1_000_000_000:.2f}B"
    if f >= 1_000_000:
        return f"${f/1_000_000:.2f}M"
    if f >= 1_000:
        return f"${f/1_000:.2f}K"
    if f >= 1:
        return f"${f:,.4f}"
    return f"${f:.{max(digits, 2)}f}"


def age_text(created_ts: Any) -> str:
    if not created_ts:
        return "未知"
    try:
        ts = float(created_ts)
        created = ts / 1000.0 if ts > 10**12 else ts
        hours = (time.time() - created) / 3600.0
    except (TypeError, ValueError):
        return "未知"
    if hours < 0:
        return "未知"
    if hours < 24:
        return f"{hours:.1f}h"
    return f"{hours/24:.1f}d"


# ---------------------------------------------------------------------------
# 页面初始化
# ---------------------------------------------------------------------------
st.set_page_config(
    page_title="Solana 一级市场监控台",
    page_icon="📡",
    layout="wide",
    initial_sidebar_state="expanded",
)
theme.inject_css()

# 标题
st.markdown(
    '<div style="display:flex;align-items:baseline;gap:10px;margin-bottom:4px;">'
    '<h1 style="margin:0;">Solana 一级市场监控台</h1>'
    '<span class="foot-note">新币 / Meme · 自动检索 · AI 研判 · Telegram 推送</span>'
    '</div>',
    unsafe_allow_html=True,
)
st.markdown("<hr style='border-color:#233047;margin:.4rem 0 1rem;'>", unsafe_allow_html=True)


# ---------------------------------------------------------------------------
# 配置加载（环境变量 + 界面持久化开关）
# ---------------------------------------------------------------------------
def load_runtime_settings() -> Settings:
    """从 .env + kv_store 合并出运行时配置。"""
    base = get_settings()
    try:
        # 界面持久化的开关优先
        base.telegram_enabled = storage.kv_get("ui_telegram_enabled", "true" if base.telegram_enabled else "false") == "true"
        for k in base.push_enabled:
            base.push_enabled[k] = storage.kv_get(f"ui_push_{k}", "true" if base.push_enabled[k] else "false") == "true"
        base.btc_threshold_pct = float(storage.kv_get("ui_btc_threshold", str(base.btc_threshold_pct)))
        base.default_refresh_seconds = int(storage.kv_get("ui_refresh", str(base.default_refresh_seconds)))
    except Exception:  # noqa: BLE001
        pass
    return base


settings = load_runtime_settings()

# 部署版本（每次重要发布 bump 一次，用于确认 Streamlit 是否已部署最新代码）
DEPLOY_VERSION = "2026-12-14-0210-v8"

# ---------------------------------------------------------------------------
# 界面模式（三合一：文档全息大屏 / 实时数据看板 / 多智能体控制台）
# ---------------------------------------------------------------------------
with st.sidebar:
    st.caption(f"📦 部署版本：`{DEPLOY_VERSION}`")
    st.markdown("### 🧭 界面模式")
    _mode = st.radio(
        "选择界面",
        ["🛰 真实大屏", "📊 实时数据看板", "🧠 多智能体控制台", "💸 收益面板"],
        index=0,
        help="🛰 真实大屏=按演示大屏布局、全部真实数据驱动；📊 实时数据看板=真实数据引擎+AI研判；🧠 多智能体=RECON/RESEARCH/CHART/BRAIN 流水线；💸 收益面板=300SOL 模拟资金自主交易与盈亏",
    )

# 收益面板（300 SOL 模拟资金自主交易，DexScreener 真实行情驱动）
if _mode == "💸 收益面板":
    try:
        from core.paper.console import render_paper_console
        render_paper_console(settings)
    except Exception as _e:  # pragma: no cover - 面板异常不应影响其他模式
        st.error(f"收益面板初始化失败：{_e}")
        st.stop()
    st.stop()

# 多智能体控制台（文档第二步：RECON / RESEARCH / CHART / BRAIN 流水线）
if _mode == "🧠 多智能体控制台":
    try:
        from core.multi.ui import render_multi_console
        render_multi_console(settings)
    except Exception as _e:  # pragma: no cover - 控制台异常不应影响看板
        st.error(f"多智能体控制台初始化失败：{_e}")
        st.stop()
    st.stop()

# 真实数据大屏（按演示大屏布局，全部接 Supabase + Jupiter/DexScreener/CoinGecko 真实数据）
if _mode == "🛰 真实大屏":
    try:
        from core.paper.dashboard import render_real_dashboard
        render_real_dashboard(settings)
    except Exception as _e:  # pragma: no cover - 大屏异常不应影响看板
        st.error(f"真实大屏加载失败：{_e}")
        st.code(str(_e), language="text")
    st.stop()

# ---------------------------------------------------------------------------
# 侧边栏（实时数据看板）
# ---------------------------------------------------------------------------
with st.sidebar:
    st.markdown("### 🎛 控制台")

    # 添加币种
    st.markdown("**添加监控币种（仅需 Solana 合约地址）**")
    with st.form("add_token_form", clear_on_submit=True):
        new_addr = st.text_input(
            "合约地址",
            placeholder="例如 EKpQGSJtjMFqKZ9KQanSqYXRcF8fBopzLHYxdM65zcjm",
            label_visibility="collapsed",
        )
        submit = st.form_submit_button("➕ 添加并自动检索", use_container_width=True)
    if submit:
        addr = (new_addr or "").strip()
        if not (32 <= len(addr) <= 44) or not all(c in BASE58_CHARS for c in addr):
            st.error("请输入合法的 Solana 合约地址（Base58，通常 32~44 位）")
        else:
            existed = storage.get_token(addr) is not None
            storage.add_token(addr)
            if existed:
                st.success("地址已存在，已激活监控")
            else:
                st.success("已添加，正在自动检索与抓取行情…")
            st.rerun()

    # 币种列表
    tokens = storage.list_tokens()
    st.markdown(f"**监控列表（{len(tokens)}）**")
    if tokens:
        del_sel = st.selectbox("管理币种", [t["address"] for t in tokens],
                               format_func=lambda a: f"{storage.get_token(a).get('symbol') or a[:8]}…  {a[:8]}…"
                               if storage.get_token(a) else a,
                               label_visibility="collapsed")
        c1, c2 = st.columns(2)
        if c1.button("🗑 删除", use_container_width=True):
            storage.remove_token(del_sel)
            st.rerun()
        if c2.button("🔍 重新检索", use_container_width=True):
            st.session_state["force_research"] = True
            st.session_state["force_ai"] = True
            st.rerun()
    else:
        st.info("暂无监控币种，请在上方添加 Solana 合约地址")

    st.markdown("---")
    # 刷新频率
    refresh_sec = st.select_slider(
        "自动刷新间隔", options=[15, 30, 60, 120, 300, 600],
        value=settings.default_refresh_seconds,
        format_func=lambda v: f"{v}秒" if v < 60 else f"{v//60}分钟",
    )
    if refresh_sec != settings.default_refresh_seconds:
        storage.kv_set("ui_refresh", str(refresh_sec))
        settings.default_refresh_seconds = refresh_sec

    # 手动操作
    b1, b2 = st.columns(2)
    if b1.button("🔄 立即刷新", use_container_width=True):
        st.session_state["force_fetch"] = True
    if b2.button("🤖 AI 强制分析", use_container_width=True):
        st.session_state["force_ai"] = True

    # 推送开关
    st.markdown("---")
    st.markdown("**Telegram 推送**")
    tg_enabled = st.toggle("开启推送", value=settings.telegram_enabled)
    if tg_enabled != settings.telegram_enabled:
        storage.kv_set("ui_telegram_enabled", "true" if tg_enabled else "false")
        settings.telegram_enabled = tg_enabled
    with st.expander("推送场景开关", expanded=False):
        for k, label in [("buy", "🟢 新买入建议"), ("sell", "🔴 卖出/止盈建议"),
                         ("stop", "⛔ 止损建议"), ("market", "📊 大盘异常"),
                         ("policy", "📰 重大政策"), ("volume", "🔥 量能异动"),
                         ("symmetry", "📐 对称结构")]:
            cur = settings.push_enabled.get(k, True)
            val = st.toggle(label, value=cur, key=f"push_{k}_ui")
            if val != cur:
                storage.kv_set(f"ui_push_{k}", "true" if val else "false")
                settings.push_enabled[k] = val
    st.markdown(f"<div class='foot-note'>接收人 Chat ID：<code>{settings.telegram_chat_id}</code></div>", unsafe_allow_html=True)

    st.markdown("---")
    with st.expander("⚙️ 高级设置"):
        thr = st.number_input("BTC 异常阈值（%）", min_value=1.0, max_value=20.0,
                              value=float(settings.btc_threshold_pct), step=0.5)
        if thr != settings.btc_threshold_pct:
            storage.kv_set("ui_btc_threshold", str(thr))
            settings.btc_threshold_pct = thr
        llm_status = "✅ 已配置" if settings.llm_api_key else "⚠️ 未配置（使用规则引擎）"
        st.markdown(f"LLM：{llm_status}")
        st.markdown(f"Birdeye Key：{'✅' if settings.birdeye_api_key else '未配置（持有人详情受限）'}")
        st.markdown(f"<div class='foot-note'>完整配置见 .env 文件。修改后重启生效。</div>", unsafe_allow_html=True)

    st.markdown("---")
    st.markdown("#### 📡 最近推送记录")
    alerts = storage.list_alerts(limit=8)
    if alerts:
        for a in alerts:
            t = time.strftime("%m-%d %H:%M", time.localtime(a["ts"]))
            sent_icon = "✅" if a["sent"] else "⛔"
            st.markdown(f"{sent_icon} `{t}` {a['title']}")
    else:
        st.markdown("<div class='foot-note'>暂无推送记录</div>", unsafe_allow_html=True)

# ---------------------------------------------------------------------------
# 自动刷新
# ---------------------------------------------------------------------------
st_autorefresh(interval=refresh_sec * 1000, key="auto_refresh")

# ---------------------------------------------------------------------------
# 数据刷新决策
# ---------------------------------------------------------------------------
force_fetch = st.session_state.pop("force_fetch", False)
force_ai = st.session_state.pop("force_ai", False)
force_research = st.session_state.pop("force_research", False)

now = time.time()
last_fetch = st.session_state.get("last_fetch_ts", 0.0)
stale = (now - last_fetch) > refresh_sec or force_fetch or last_fetch == 0.0

if stale or "data" not in st.session_state:
    if tokens:
        with st.spinner("正在抓取行情 / K线 / 持有人 / 自动检索…"):
            data = engine.refresh_all(tokens, settings, force_ai=force_ai, force_research=force_research)
    else:
        data = {
            "snapshots": {}, "ohlcv_maps": {}, "holders_maps": {}, "metrics_map": {},
            "advice_map": {}, "rule_map": {}, "btc_info": {"abnormal": False},
            "policy_news": [], "sent": {}, "errors": [],
        }
    st.session_state["data"] = data
    st.session_state["last_fetch_ts"] = time.time()
else:
    data = st.session_state["data"]

# ---------------------------------------------------------------------------
# 数据状态栏（科技感标签：刷新时间 / 数据源健康 / 研判模式）
# ---------------------------------------------------------------------------
if tokens:
    elapsed = int(time.time() - st.session_state.get("last_fetch_ts", time.time()))
    err_n = len(data.get("errors") or [])
    ai_used = any((a or {}).get("source") == "llm" for a in (data.get("advice_map") or {}).values())
    mode_txt = "AI 大模型研判" if ai_used else "规则引擎基线"
    chips = (
        f'<span class="status-chip"><span class="status-dot status-ok"></span>上次刷新 {elapsed}s 前</span>'
        f'<span class="status-chip {"status-chip-neutral" if err_n else ""}">'
        f'<span class="status-dot {"status-warn" if err_n else "status-ok"}"></span>数据源'
        f'{"正常" if not err_n else f"{err_n} 项告警"}</span>'
        f'<span class="status-chip status-chip-neutral">研判：{mode_txt}</span>'
    )
    st.markdown(f'<div style="margin-bottom:10px">{"".join(chips)}</div>', unsafe_allow_html=True)

# ---------------------------------------------------------------------------
# 主区：大盘
# ---------------------------------------------------------------------------
btc_info = data.get("btc_info") or {"abnormal": False}
kpis = [
    {"label": "BTC 价格", "value": f"${float(btc_info.get('price') or 0):,.0f}",
     "sub": f"24h {(btc_info.get('change_24h') or 0):+.2f}%",
     "cls": "up" if (btc_info.get('change_24h') or 0) >= 0 else "down"},
    {"label": "基线价格", "value": f"${float(btc_info.get('baseline_price') or 0):,.0f}",
     "sub": "监控锚点", "cls": ""},
    {"label": "偏离幅度", "value": f"{(btc_info.get('deviation_pct') or 0):+.2f}%",
     "sub": f"阈值 ±{float(btc_info.get('threshold_pct') or 5):.0f}%",
     "cls": "up" if (btc_info.get('deviation_pct') or 0) >= 0 else "down"},
    {"label": "监控币种", "value": len(tokens), "sub": "SOL 一级市场", "cls": ""},
]
with st.container():
    components.panel_open("大盘总览 · Bitcoin 基准")
    components.kpi_grid(kpis)
    if btc_info.get("abnormal"):
        dev = float(btc_info.get("deviation_pct") or 0)
        direction = "⚠️ 异常上涨" if dev >= 0 else "⚠️ 异常下跌"
        components.alert_banner(
            "red" if dev < 0 else "amber",
            f"BTC {direction} {dev:+.2f}%",
            f"已超出 ±{float(btc_info.get('threshold_pct') or 5):.0f}% 阈值，请检查仓位与止损纪律（已推送 Telegram）",
        )
    else:
        components.alert_banner("green", "大盘正常", f"BTC 相对基线波动在阈值内")
    components.panel_close()

# 政策消息
policy_news = data.get("policy_news") or []
if policy_news:
    components.panel_open("重大政策 / 宏观消息", key="highlight")
    top = policy_news[0]
    components.alert_banner(
        "amber", "重大政策消息",
        f"{top.get('title', '')[:120]} [来源 {top.get('source', '')}]",
    )
    with st.expander(f"查看最近 {len(policy_news)} 条政策/宏观新闻"):
        for n in policy_news:
            st.markdown(f"- [{n.get('title', '')}]({n.get('link', '')}) <span class='dim'>· {n.get('source', '')} · {n.get('published', '')}</span>", unsafe_allow_html=True)
    components.panel_close()

# 推送反馈
sent = data.get("sent") or {}
if sent:
    with st.expander(f"📣 本次刷新已触发 {len(sent)} 条推送"):
        for k in sent:
            st.markdown(f"- ✅ {k}")

# 错误提示
errors = data.get("errors") or []
if errors:
    with st.expander(f"⚠️ 数据源告警（{len(errors)}）"):
        for e in errors[:12]:
            st.markdown(f"<div class='foot-note'>{e}</div>", unsafe_allow_html=True)

st.markdown("<hr style='border-color:#233047;margin:1rem 0;'>", unsafe_allow_html=True)

# ---------------------------------------------------------------------------
# 主区：币种详情卡
# ---------------------------------------------------------------------------
if not tokens:
    st.info("👈 左侧添加 Solana 合约地址，开始监控你的第一批一级市场新币")
else:
    snapshots = data.get("snapshots") or {}
    for i, t in enumerate(tokens):
        addr = t["address"]
        snap = snapshots.get(addr) or {}
        if not snap or not snap.get("ok"):
            external_url = f"https://dexscreener.com/solana/{addr}"
            st.markdown(
                f"<div class='panel'>"
                f"<b>{addr[:10]}…</b> 暂无行情数据 "
                f"（[去 DexScreener 核对合约]({external_url})）。错误：{snap.get('errors', ['未知'])[:1]}"
                f"</div>",
                unsafe_allow_html=True,
            )
            continue

        symbol = snap.get("symbol") or addr[:8]
        name = snap.get("name") or symbol
        price = float(snap.get("price_usd") or 0)
        chg24 = float(snap.get("price_change_h24") or 0)
        chg_cls = "up" if chg24 >= 0 else "down"

        # ---- 卡片头 ----
        st.session_state["_tf_ctx"] = addr  # 供 K 线 radio 使用唯一 key
        head_left, head_right = st.columns([3.2, 1.4])
        with head_left:
            st.markdown(
                f"<h3 style='margin:0'>💠 {html_esc(symbol)} <span class='dim' style='font-weight:400;font-size:.9rem;'>{html_esc(name)}</span>"
                f" <span class='{chg_cls}' style='font-size:1rem;'>{chg24:+.2f}%</span></h3>"
                f"<div class='foot-note'>{addr[:14]}…{addr[-6:]} · DEX {html_esc(snap.get('dex_id',''))} "
                f"· 上线 {snap.get('pair_created_at') and age_text(snap['pair_created_at'])}</div>",
                unsafe_allow_html=True,
            )
        with head_right:
            st.markdown(
                f"<div style='text-align:right'><div style='font-size:1.6rem;font-weight:800;'>{fmt_money(price, digits=8)}</div>"
                f"<div class='foot-note'>市值 {fmt_money(snap.get('market_cap'))} · 流动性 {fmt_money(snap.get('liquidity_usd'))}</div></div>",
                unsafe_allow_html=True,
            )

        # ---- AI 建议卡（置于最显眼位置） ----
        advice = (data.get("advice_map") or {}).get(addr) or {}
        if advice:
            components.render_advice(advice, snap)
        st.markdown("<div style='height:8px'></div>", unsafe_allow_html=True)

        # ---- KPI ----
        holders = (data.get("holders_maps") or {}).get(addr) or {}
        kpi_items = [
            {"label": "价格", "value": fmt_money(price, digits=8), "cls": "",
             "sub": f"M5 {float(snap.get('price_change_m5') or 0):+.2f}% · H1 {float(snap.get('price_change_h1') or 0):+.2f}%"},
            {"label": "市值", "value": fmt_money(snap.get("market_cap")), "sub": f"FDV {fmt_money(snap.get('fdv'))}", "cls": ""},
            {"label": "流动性", "value": fmt_money(snap.get("liquidity_usd")),
             "sub": "风险: " + ("高" if (snap.get("liquidity_usd") or 0) < 20000 else ("中" if (snap.get("liquidity_usd") or 0) < 100000 else "低")),
             "cls": "down" if (snap.get("liquidity_usd") or 0) < 20000 else ("amber" if (snap.get("liquidity_usd") or 0) < 100000 else "up")},
            {"label": "24h 成交量", "value": fmt_money(snap.get("volume_h24")), "sub": "成交活跃度", "cls": ""},
            {"label": "合约持有人", "value": (f"{holders.get('holder_count'):,.0f}" if holders.get("holder_count") else "—"),
             "sub": f"前10集中度 {holders.get('concentration_top10') if holders.get('concentration_top10') is not None else '—'}%",
             "cls": "down" if (holders.get("concentration_top10") or 0) > 60 else ""},
            {"label": "综合评分", "value": f"{((data.get('metrics_map') or {}).get(addr) or {}).get('score', {}).get('total', '—')}",
             "sub": "规则引擎基线", "cls": "accent"},
        ]
        components.kpi_grid(kpi_items)

        # ---- 量能表 ----
        tf_vol = ((data.get("metrics_map") or {}).get(addr) or {}).get("volume_tf") or {}
        st.markdown("**量能面板（成交量 / 量比）**")
        vol_rows = []
        for tf in ["5m", "15m", "30m", "1h", "4h"]:
            v = tf_vol.get(tf) or {}
            ratio = v.get("volume_ratio") or 0
            vol_rows.append({
                "周期": {"5m": "5分钟", "15m": "15分钟", "30m": "30分钟", "1h": "1小时", "4h": "4小时"}[tf],
                "成交量(USD)": fmt_money(v.get("window_volume"), digits=0),
                "平均成交量": fmt_money(v.get("avg_volume"), digits=0),
                "量比": f"{ratio:.2f}x",
                "异动": "🔥 放量" if ratio >= 2 else ("📈 活跃" if ratio >= 1.2 else "—"),
            })
        vol_df = pd.DataFrame(vol_rows)
        st.dataframe(vol_df, use_container_width=True, hide_index=True, height=min(180, 26 * len(vol_df) + 38))

        # ---- K 线 ----
        with st.expander(f"📈 多周期 K 线（EMA + 对称结构）", expanded=True):
            ohlcv_map = (data.get("ohlcv_maps") or {}).get(addr) or {}
            components.render_kline_selector(ohlcv_map)

        # ---- 自动检索信息 ----
        research = snap.get("_research") or {}
        with st.expander(f"🔍 自动检索信息（项目方 / KOL / 大户 / 庄家特征）", expanded=False):
            if research:
                components.render_research(research, symbol)
            else:
                st.info("尚未检索，点击侧边栏「重新检索」触发")

        st.markdown("<hr style='border-color:#233047;margin:1rem 0 1.4rem;'>", unsafe_allow_html=True)

# ---------------------------------------------------------------------------
# 页脚
# ---------------------------------------------------------------------------
st.markdown(
    "<div class='foot-note' style='margin-top:2rem'>"
    "数据源：DexScreener · GeckoTerminal · Jupiter · CoinGecko · Solana RPC · Google News（均为免费公开接口）　|　"
    "AI 研判仅供辅助决策，不构成投资建议。"
    "</div>",
    unsafe_allow_html=True,
)


def age_text(created_ts: Any) -> str:
    try:
        ts = float(created_ts)
        if ts > 10**12:
            ts = ts / 1000.0
        age_h = (time.time() - ts) / 3600.0
        if age_h < 1:
            return f"{age_h*60:.0f}分钟"
        if age_h < 24:
            return f"{age_h:.1f}小时"
        return f"{age_h/24:.1f}天"
    except (TypeError, ValueError):
        return "—"