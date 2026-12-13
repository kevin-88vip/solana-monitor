"""收益面板：300 SOL 模拟资金自主交易（真实 DexScreener 行情驱动）。

展示账户/持仓/交易/决策/日志；支持手动一轮扫描与自动刷新（autorefresh）。
所有数据来自 Supabase 真实验收；未初始化账户按引导点击初始化并扫描。
"""
from __future__ import annotations

import datetime as dt
import time
from typing import Any, Dict, List, Optional

import streamlit as st

from core.multi.pipeline import run_pipeline
from core.paper.engine import PaperTradingEngine
from core.paper.scanner import PaperScanner, fetch_sol_price, fetch_token_price
from core.paper.storage import PaperStorage

try:
    from streamlit_autorefresh import st_autorefresh
except Exception:  # pragma: no cover
    st_autorefresh = None


# 版本号变化（部署新代码）时强制重建服务实例，避免旧代码被缓存
_SERVICE_VERSION = "2026-12-14-v3"


def _get_services():
    """初始化存储 / 引擎 / 扫描器（session 级复用，进程重启或版本变更后重建）。"""
    state = st.session_state
    key = "_paper_svc"
    if state.get("_paper_svc_ver") != _SERVICE_VERSION:
        storage = PaperStorage()
        engine = PaperTradingEngine(storage, fetch_sol_price)
        scanner = PaperScanner(engine, run_pipeline)
        state[key] = (storage, engine, scanner)
        state["_paper_svc_ver"] = _SERVICE_VERSION
    return state[key]


def _fmt(x: Any, digits: int = 2) -> str:
    try:
        return f"{float(x):,.{digits}f}"
    except Exception:
        return "-"


def _df_rows(raw, cols):
    out = []
    for r in raw:
        row = {}
        for c in cols:
            row[c] = r.get(c)
        out.append(row)
    return out


def render_paper_console(_settings=None) -> None:
    st.markdown("## 💸 收益面板 · 300 SOL 模拟资金自主交易")
    st.caption("真实 DexScreener 行情驱动 · 模拟资金记账 · 不涉及真实钱包 · 每笔受风控约束（单笔≤20%、全链条防超卖）")

    try:
        storage, engine, scanner = _get_services()
    except Exception as e:
        st.error(
            f"Supabase 初始化失败：{e}\n\n"
            "请在 Streamlit Cloud → Settings → Advanced settings → Secrets 配置：\n"
            "`COZE_SUPABASE_URL`、`COZE_SUPABASE_ANON_KEY`、`COZE_SUPABASE_SERVICE_ROLE_KEY`"
        )
        st.stop()

    acct = storage.get_account()

    # ---------- 操作区 ----------
    c1, c2, c3 = st.columns([1, 1, 2])
    run_now = c1.button("🔄 初始化并扫描交易一轮", use_container_width=True, type="primary")
    auto_on = c2.checkbox("⏱ 自动交易（每 60s 一轮）", value=st.session_state.get("paper_auto", True), key="paper_auto")
    if st_autorefresh and auto_on:
        st_autorefresh(interval=60_000, key="paper_auto_refresh")

    if run_now or auto_on:
        with st.spinner("扫描候选 + 多智能体研判 + 模拟交易中..."):
            try:
                res = scanner.run_cycle()
                st.success(
                    f"本轮完成：候选 {res.get('candidates', 0)} 个 · 买入 {sum(1 for t in res.get('trades', []) if t.get('executed'))} 笔 · 止盈/止损 {len(res.get('closed', []))} 笔"
                    if res.get("ok") else f"本轮未执行：{res.get('error')}"
                )
            except Exception as e:  # pragma: no cover
                st.error(f"扫描失败：{e}")

    # 重新读取最新账户
    acct = storage.get_account()

    # ---------- 账户概览 ----------
    if not acct or not acct.get("initial_capital_usd"):
        st.info("账户尚未初始化：点击上方「🔄 初始化并扫描交易一轮」（需能访问 DexScreener 真实行情）。")
        st.stop()

    snap = engine.account_snapshot(fetch_token_price, account=acct)
    k1, k2, k3, k4, k5 = st.columns(5)
    k1.metric("初始资金", f"{_fmt(acct.get('initial_capital_sol'), 0)} SOL", f"= ${_fmt(snap['initial_capital_usd'])}")
    k2.metric("账户权益", f"${_fmt(snap['equity_usd'])}", f"余额 ${_fmt(snap['balance_usd'])}")
    k3.metric("已实现盈亏", f"${_fmt(snap['realized_pnl_usd'])}", f"{snap['pnl_pct']:+.2f}%")
    k4.metric("未实现盈亏", f"${_fmt(snap['unrealized_pnl_usd'])}")
    k5.metric("持仓数", f"{len(snap['positions'])}")

    # ---------- 持仓 ----------
    st.markdown("#### 📦 当前持仓")
    if snap["positions"]:
        pos_rows = [
            {
                "symbol": p.get("symbol"),
                "entry": p.get("entry_price_usd"),
                "quantity": p.get("quantity"),
                "invested_usd": p.get("invested_usd"),
                "tp": p.get("take_profit_price"),
                "sl": p.get("stop_loss_price"),
                "opened_at": (p.get("opened_at") or "")[:19].replace("T", " "),
            }
            for p in snap["positions"]
        ]
        st.dataframe(pos_rows, use_container_width=True, hide_index=True)
    else:
        st.caption("当前无持仓")

    # ---------- 交易 / 决策 / 日志 ----------
    tab1, tab2, tab3 = st.tabs(["📜 交易流水", "🧠 决策记录", "🗒 运行日志"])
    with tab1:
        trades = storage.recent_trades(50)
        if trades:
            st.dataframe(_df_rows(trades, ["created_at", "symbol", "side", "price_usd", "quantity", "cost_usd", "reason"]), use_container_width=True, hide_index=True)
        else:
            st.caption("暂无成交")
    with tab2:
        decs = storage.recent_decisions(50)
        if decs:
            st.dataframe(_df_rows(decs, ["created_at", "symbol", "decision", "score", "confidence", "priority", "reason", "tp_price", "sl_price"]), use_container_width=True, hide_index=True)
        else:
            st.caption("暂无决策记录（扫描后再来查看）")
    with tab3:
        logs = storage.recent_logs(50)
        if logs:
            st.dataframe(_df_rows(logs, ["created_at", "level", "module", "message"]), use_container_width=True, hide_index=True)
        else:
            st.caption("暂无运行日志")

    st.caption(f"下次自动轮询：{'每 60 秒' if auto_on else '手动触发'} · 数据实时读自 Supabase（重启不丢失）")