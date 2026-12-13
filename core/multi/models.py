# -*- coding: utf-8 -*-
"""多智能体流水线数据模型"""
from __future__ import annotations

from enum import Enum
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field


class CheckResult(BaseModel):
    name: str
    status: str = "pass"  # pass / fail / na（na=数据源缺失或需增强 Key，真实未获取）
    passed: bool = True
    score: float = Field(ge=0, le=100)
    detail: str = ""


class ReconReport(BaseModel):
    agent: str = "RECON"
    address: str
    symbol: str = ""
    name: str = ""
    chain: str = "solana"
    checks: List[CheckResult] = []
    score: float = 0.0
    passed: bool = False
    raw: Dict[str, Any] = {}
    summary: str = ""
    ts: Optional[str] = None


class ResearchItem(BaseModel):
    kind: str  # whale / kol / smart_money / news
    label: str
    detail: str = ""
    extra: Dict[str, Any] = Field(default_factory=dict)


class ResearchReport(BaseModel):
    agent: str = "RESEARCH"
    address: str
    items: List[ResearchItem] = []
    score: float = 0.0
    passed: bool = False
    summary: str = ""
    ts: Optional[str] = None


class ChartReport(BaseModel):
    agent: str = "CHART"
    address: str
    timeframe: str = "15m"
    trend: str = "neutral"
    ema_relation: str = ""
    volume_ratio: float = 0.0
    symmetry: Dict[str, Any] = Field(default_factory=dict)
    score: float = 0.0
    passed: bool = False
    summary: str = ""
    ts: Optional[str] = None


class BrainDecision(BaseModel):
    agent: str = "BRAIN"
    address: str
    symbol: str = ""
    decision: str = "观望"  # 买入 / 止盈 / 止损 / 观望
    confidence: float = Field(ge=0, le=100, default=0)
    priority: str = "中"  # 高 / 中 / 低
    price: float = 0.0
    reason: str = ""
    evidence: List[str] = []
    auto_trade: bool = False
    score: float = 0.0
    take_profit: float = 0.0
    stop_loss: float = 0.0
    risk_flag: bool = False
    smoke_tested: str = "na"
    ts: Optional[str] = None


class PipelineResult(BaseModel):
    address: str
    reports: Dict[str, Any] = Field(default_factory=dict)
    decision: BrainDecision
    evolution_triggered: bool = False
    evolution_log: Optional[Dict[str, Any]] = None


class AnalyzeRequest(BaseModel):
    address: str
    force: bool = False


class StrategyLearnRequest(BaseModel):
    text: str


class EvolutionEntry(BaseModel):
    id: int
    ts: int
    agent: str
    action: str
    detail: str
    old_snapshot: Dict[str, float] = Field(default_factory=dict)
    new_snapshot: Dict[str, float] = Field(default_factory=dict)


class RollbackRequest(BaseModel):
    entry_id: int