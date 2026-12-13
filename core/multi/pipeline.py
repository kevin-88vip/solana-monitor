# -*- coding: utf-8 -*-
"""多智能体流水线：RECON → RESEARCH → CHART → BRAIN + 进化日志 + 决策落库 + TG 推送"""
from __future__ import annotations

import time
from typing import Any, Dict, List, Optional

from . import db
from .agents.brain import BrainAgent
from .agents.chart import ChartAgent
from .agents.recon import ReconAgent
from .agents.research import ResearchAgent
from .config import settings
from .llm_advisor import llm_judge
from .models import AnalyzeRequest, PipelineResult
from .tg import tg_notify

_recon = ReconAgent()
_research = ResearchAgent()
_chart = ChartAgent()
_brain = BrainAgent()

_last_run: Dict[str, float] = {}
_HOLD_SECONDS = 8.0  # 同一合约去重间隔，避免重复扫描


def run_pipeline(address: str, force: bool = False) -> Dict[str, Any]:
    address = (address or "").strip()
    if not address:
        raise ValueError("address required")
    now = time.time()
    if not force and address in _last_run and now - _last_run[address] < _HOLD_SECONDS:
        # 返回最近一次决策（避免高频重复扫描）
        latest = db.list_decisions(limit=1)
        if latest:
            return {"cached": True, "address": address, "decision": latest[0]}

    t0 = time.time()
    recon_obj = _recon.analyze(address)
    evolution: List[Any] = []

    recon = _as_dict(recon_obj)
    reports: Dict[str, Any] = {"recon": recon}
    early_stop = not bool(recon.get("passed", False)) and not force

    if early_stop:
        reports["research"] = {"agent": "RESEARCH", "address": address, "items": [],
                               "score": 0, "summary": "RECON 未通过，跳过调研"}
        reports["chart"] = {"agent": "CHART", "address": address, "score": 0,
                            "summary": "RECON 未通过，跳过图表分析"}
        brain = _brain.analyze(address, {"recon": reports["recon"],
                                         "research": reports["research"],
                                         "chart": reports["chart"]})
    else:
        research = _research.analyze(address)
        reports["research"] = _as_dict(research)
        chart = _chart.analyze(address)
        reports["chart"] = _as_dict(chart)
        # LLM 增强（可选）
        llm = llm_judge({"recon": reports["recon"], "research": reports["research"],
                         "chart": reports["chart"]})
        if llm:
            reports["llm"] = llm
        brain = _brain.analyze(address, {"recon": reports["recon"],
                                         "research": reports["research"],
                                         "chart": reports["chart"]})

    brain_dict = _as_dict(brain)
    reports["brain"] = brain_dict

    # LLM 覆盖（仅当 LLM 给出明确决策且与规则一致方向时才采纳 reason/阈值参考）
    llm_extra = reports.get("llm")
    if llm_extra and isinstance(llm_extra, dict):
        d = str(llm_extra.get("decision", ""))
        if d in ("买入", "止盈", "止损", "观望"):
            brain_dict["reason"] = ("LLM裁决: " + llm_extra.get("reason", "") +
                                    "（规则分 " + str(brain_dict.get("score")) + "）")
            brain_dict["confidence"] = round(
                0.6 * float(brain_dict.get("confidence") or 0) +
                0.4 * float(llm_extra.get("confidence") or 0), 2)

    symbol = (reports["recon"].get("market_snapshot") or {}).get("symbol", "")
    decision_id = db.save_decision(
        address, symbol, brain_dict.get("decision", "观望"),
        brain_dict.get("confidence", 0), brain_dict.get("priority", "中"),
        brain_dict.get("price", 0), brain_dict.get("reason", ""), reports,
        bool(brain_dict.get("auto_trade", False)),
    )

    # TG 推送（决策变化或风控时）
    if settings.TG_ENABLED and brain_dict.get("decision") in ("买入", "止损"):
        tg_notify(address, symbol, brain_dict)

    _last_run[address] = time.time()
    elapsed = round(time.time() - t0, 2)
    return {
        "cached": False,
        "address": address,
        "reports": reports,
        "decision": brain_dict,
        "decision_id": decision_id,
        "evolution_triggered": bool(evolution),
        "elapsed_s": elapsed,
    }


def _as_dict(obj: Any) -> Dict[str, Any]:
    if hasattr(obj, "model_dump"):
        return obj.model_dump()
    return dict(obj) if isinstance(obj, dict) else {"raw": str(obj)}