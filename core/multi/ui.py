# -*- coding: utf-8 -*-
"""
多智能体控制台 —— Streamlit 渲染层
====================================
对应文档第二步：
  合约地址 → RECON 侦查扫描 → RESEARCH 市场调研 → CHART 图表分析 → BRAIN 中央大脑 → 决策
另含：策略文本学习（接口二）、进化日志查看、一键进化触发。
"""
from __future__ import annotations

import time
from typing import Any

import streamlit as st

from core.multi.pipeline import run_pipeline
from core.multi import strategy_parser
from core.multi import db
from core.multi.config import settings as ms

BASE58_CHARS = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"


def _valid_addr(a: str) -> bool:
    a = (a or "").strip()
    return 32 <= len(a) <= 44 and all(c in BASE58_CHARS for c in a)


def _s(v: Any, d: str = "—") -> str:
    if v is None or v == "" or v == []:
        return d
    return str(v)


def _status_badge(status: str) -> str:
    m = {"pass": "🟢", "warn": "🟡", "fail": "🔴", "na": "⚪", "ok": "🟢"}
    return f"{m.get(str(status).lower(), '⚪')} {str(status).upper()}"


def _agent_card(title: str, report: dict) -> None:
    if not report:
        st.caption(f"{title}：无输出")
        return
    score = report.get("score")
    passed = report.get("passed")
    summary = report.get("summary") or "无摘要"
    with st.expander(f"{title}　[得分 {_s(score)}]　[{_s(passed)}]", expanded=True):
        st.markdown(f"**摘要**：{summary}")
        checks = report.get("checks") or []
        items = report.get("items") or []
        for c in checks:
            st.markdown(
                f"- {_status_badge(c.get('status'))} **{c.get('name')}**　{_s(c.get('detail'))}"
            )
        for it in items:
            st.markdown(
                f"- {_status_badge(it.get('status'))} **{it.get('label')}**　{_s(it.get('detail'))}"
            )
        extra = report.get("details") or report.get("params") or {}
        if extra and isinstance(extra, dict):
            keys = list(extra.keys())[:6]
            for k in keys:
                st.markdown(f"  · `{k}` = {_s(extra[k])}")


def render_multi_console(app_settings: Any) -> None:
    db.init_db()
    st.markdown(
        '<h1 style="margin:0;">🧠 多智能体流水线</h1>'
        '<span class="foot-note">RECON 侦查 → RESEARCH 调研 → CHART 图表 → BRAIN 大脑 · 自我进化</span>',
        unsafe_allow_html=True,
    )
    st.markdown("<hr style='border-color:#233047;margin:.4rem 0 1rem;'>", unsafe_allow_html=True)

    col_a, col_b = st.columns([1.4, 1])
    with col_a:
        st.markdown("**接口一：输入 Solana 合约地址 → 四智能体流水线决策**")
        with st.form("multi_scan_form", clear_on_submit=False):
            addr = st.text_input(
                "合约地址", placeholder="例如 DezXAZ8z7PnrnRJjz3wXBoRgixCa6xjnB7YaB1pPB263",
                label_visibility="collapsed")
            force = st.checkbox("强制全流程（网络失败也运行 RESEARCH/CHART，便于查看降级）", value=False)
            run_btn = st.form_submit_button("🚀 运行四智能体流水线", use_container_width=True)

        if run_btn:
            if not _valid_addr(addr):
                st.error("请输入合法的 Solana 合约地址（Base58，通常 32~44 位）")
            else:
                with st.spinner("四智能体正在并行侦查/调研/绘图…（真实数据源超时会自动降级，请稍候）"):
                    start = time.time()
                    try:
                        result = run_pipeline(addr, force_all=force)
                    except Exception as e:  # noqa: BLE001
                        st.error(f"流水线异常：{e}")
                        result = None
                    elapsed = time.time() - start
                if result:
                    st.success(f"流水线完成（{elapsed:.1f}s）")
                    _show_decision(result)
                    _show_reports(result)
                    _show_evolution_box(result)
        else:
            st.caption("示例地址：`DezXAZ8z7PnrnRJjz3wXBoRgixCa6xjnB7YaB1pPB263`（BONK）点击运行即可体验完整决策链。")

    with col_b:
        st.markdown("**接口二：策略文本学习（喂给中央大脑）**")
        with st.form("multi_strategy_form", clear_on_submit=True):
            text = st.text_area(
                "策略描述", height=120,
                placeholder="例如：放量突破买入，止盈 30%，止损 8%，仓位 5%，盯 15m",
                label_visibility="collapsed")
            learn_btn = st.form_submit_button("🧬 学习该策略", use_container_width=True)
        if learn_btn and text.strip():
            try:
                parsed = strategy_parser.learn_strategy(text)
            except ValueError as _ve:
                st.warning(str(_ve))
                parsed = None
            if parsed:
                st.json(parsed)
                st.success("已写入知识库并应用到 BRAIN 参数 ✅")
            _refresh_params_panel()

        st.markdown("---")
        st.markdown("**🧬 进化日志（最近 8 条）**")
        evo = db.list_evolution(limit=8)
        if evo:
            for e in evo:
                st.markdown(
                    f"`[{e.get('time_str','')}]` **{e.get('agent')}**　{e.get('action')}｜{_s(e.get('detail'))[:70]}"
                )
        else:
            st.caption("暂无进化记录（流水线每分析 N 次自动进化一次，也可下方手动触发）")
        if st.button("⚡ 一键触发全角色进化", use_container_width=True):
            from core.multi.agents.brain import BrainAgent
            from core.multi.agents.recon import ReconAgent
            from core.multi.agents.research import ResearchAgent
            from core.multi.agents.chart import ChartAgent
            counts = 0
            for cls in (ReconAgent, ResearchAgent, ChartAgent, BrainAgent):
                try:
                    counts += cls().evolve()
                except Exception:  # noqa: BLE001
                    pass
            st.success(f"已触发进化（{counts} 条参数调整记录）")
            st.rerun()
        _refresh_params_panel()


def _show_decision(result: dict) -> None:
    d = result.get("decision") or {}
    act = str(d.get("decision", "观望")).upper()
    score = d.get("score")
    conf = d.get("confidence")
    icon = {"买入": "🟢", "增持": "🟢", "持有": "🔵", "观望": "⚪", "减持": "🟠", "卖出": "🔴"}.get(act, "⚪")
    c1, c2, c3, c4 = st.columns(4)
    c1.metric("🧠 大脑决策", f"{icon} {act}")
    c2.metric("综合评分", f"{score:.0f}" if isinstance(score, (int, float)) else _s(score))
    c3.metric("信心", f"{conf:.0%}" if isinstance(conf, (int, float)) else _s(conf))
    c4.metric("自动交易", "✅ 开启" if d.get("auto_trade") else "⛔ 暂停")
    evid = d.get("evidence") or []
    if evid:
        st.markdown("**决策依据：**" + "；".join(str(x) for x in evid[:6]))
    if d.get("tp") or d.get("sl"):
        st.markdown(f"**参考止盈 {_s(d.get('tp'))}　/　止损 {_s(d.get('sl'))}**")
    if d.get("reason"):
        st.info(f"💡 {d['reason']}")


def _show_reports(result: dict) -> None:
    reports = result.get("reports") or {}
    st.markdown("### 智能体分角色报告")
    _agent_card("🕵️ RECON 侦查扫描", reports.get("recon"))
    _agent_card("📊 RESEARCH 市场调研", reports.get("research"))
    _agent_card("📈 CHART 图表分析", reports.get("chart"))
    if result.get("strategy"):
        st.markdown("**本次命中的参数/策略**：" + str(result["strategy"])[:200])


def _show_evolution_box(result: dict) -> None:
    evo = result.get("evolution")
    if evo:
        st.caption(f"本次分析自动进化：{len(evo)} 条（{evo[0].get('agent')}：{_s(evo[0].get('detail'))[:60]}）")


def _refresh_params_panel() -> None:
    with st.expander("⚙️ 查看/重置智能体参数（知识库）", expanded=False):
        for agent in ("RECON", "RESEARCH", "CHART", "BRAIN"):
            params = db.get_params(agent, {})
            if params:
                st.markdown(f"**{agent}**：{_s(params)[:300]}")
        if st.button("重置全角色参数（回滚到初始权重）"):
            from core.multi.agents.recon import ReconAgent
            from core.multi.agents.research import ResearchAgent
            from core.multi.agents.chart import ChartAgent
            from core.multi.agents.brain import BrainAgent
            for cls in (ReconAgent, ResearchAgent, ChartAgent, BrainAgent):
                db.set_params(cls.name, dict(cls.default_params))
            st.success("已重置")
            st.rerun()