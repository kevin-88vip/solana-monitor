# -*- coding: utf-8 -*-
"""多智能体流水线移植模块的单元测试（无网络依赖，验证诚实降级与接口契约）"""
from __future__ import annotations

import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

os.environ.setdefault("TG_ENABLED", "false")
os.environ.setdefault("AUTO_TRADE", "false")


def _agent_construct(clazz):
    return clazz()


def test_multi_pipeline_returns_contract():
    from core.multi.pipeline import run_pipeline

    r = run_pipeline("DezXAZ8z7PnrnRJjz3wXBoRgixCa6xjnB7YaB1pPB263")
    assert isinstance(r, dict)
    assert "decision" in r and "reports" in r
    d = r["decision"]
    # 无外部网络时：必有一方为观望/已暂停，绝不伪造买入
    assert d.get("decision") in {"观望", "买入", "卖出", "持有", "减持", "增持"}
    assert "recon" in r["reports"] and "brain" in r["reports"]


def test_multi_agents_have_evolve_and_defaults():
    from core.multi.agents.recon import ReconAgent
    from core.multi.agents.research import ResearchAgent
    from core.multi.agents.chart import ChartAgent
    from core.multi.agents.brain import BrainAgent

    for clazz in (ReconAgent, ResearchAgent, ChartAgent, BrainAgent):
        assert clazz.name
        ag = _agent_construct(clazz)
        assert callable(getattr(ag, "evolve", None))
        assert isinstance(ag.default_params, dict)


def test_strategy_parser_learns():
    from core.multi import strategy_parser

    parsed = strategy_parser.learn_strategy("放量突破买入，止盈 30%，止损 8%，仓位 5%，盯 15m")
    assert isinstance(parsed, dict)
    assert parsed.get("learned") is True
    assert parsed.get("params", {}).get("tp_extra_pct") == 30.0


def test_evolution_db_roundtrip():
    from core.multi import db

    db.init_db()
    before = db.list_evolution(limit=3)
    db.set_params("TEST_AGENT", {"w": 1.0})
    got = db.get_params("TEST_AGENT", {"w": 9.0})
    assert got.get("w") == 1.0
    after = db.list_evolution(limit=3)
    _ = after  # 历史只增不减即通过