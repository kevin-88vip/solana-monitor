# -*- coding: utf-8 -*-
"""BaseAgent：所有角色共享的“数据采集→评分→根因→调参→知识库→同步”进化循环。

进化能力：
- 每个 Agent 拥有可配置参数（持久化在 SQLite）
- analyze() 后按触发条件记录案例；达到 EVOLVE_EVERY 时自动执行进化
- 进化日志完整记录 old/new 快照，可通过 rollback API 回滚
- 市场 regime 变化时可提高进化频率（由 Brain 下发指令）
"""
from __future__ import annotations

import json
import time
import traceback
from typing import Any, Dict, List, Optional

from .. import db
from ..config import settings


class BaseAgent:
    name: str = "BASE"
    # 默认参数（首次运行时写入知识库；之后从知识库读取，可回滚）
    default_params: Dict[str, float] = {}
    # 参数作用域说明（仅用于日志展示）
    param_help: Dict[str, str] = {}

    def __init__(self) -> None:
        db.init_db()
        self.params: Dict[str, float] = db.get_params(self.name, self.default_params)
        self._case_counter: int = 0
        self.forced_evolution: bool = False  # Brain 可置 True 提高进化频率

    # ---- 参数 ----
    def get_param(self, key: str, default: float = 0.0) -> float:
        return self.params.get(key, default)

    def persist_params(self) -> None:
        db.set_params(self.name, self.params)

    def _snapshot(self) -> Dict[str, float]:
        return dict(self.params)

    # ---- 案例与进化触发 ----
    def record_case(self, address: str, feature: str, label: str, outcome: float = 0.0) -> None:
        db.add_case(self.name, address, feature, label, outcome)
        self._case_counter += 1

    def maybe_evolve(self) -> Optional[Dict[str, Any]]:
        """达到进化条件时执行进化；否则返回 None"""
        try:
            if self.forced_evolution or self._case_counter >= max(1, int(settings.EVOLVE_EVERY)):
                return self._evolve()
        except Exception:  # noqa: BLE001
            return {"evolved": False, "agent": self.name, "error": traceback.format_exc()}
        return None

    def evolve(self) -> Dict[str, Any]:
        """强制触发一次进化（供 UI 一键进化 与 测试调用）"""
        return self._evolve()

    # ---- 子类实现 ----
    def _collect_cases(self) -> List[Dict[str, Any]]:
        """拉取最近案例并计算评分（数据采集 + 评分计算）"""
        return db.list_cases(self.name, limit=50)

    def _analyze_failures(self, cases: List[Dict[str, Any]]) -> str:
        """根因分析：失败案例模式聚类（子类可覆写）"""
        return "基础根因：无显著失败模式"

    def _adjust_params(self, root_cause: str) -> Dict[str, float]:
        """参数/权重调整：返回新快照（子类实现专项调整）"""
        return dict(self.params)

    # ---- 进化主流程 ----
    def _evolve(self) -> Dict[str, Any]:
        cases = self._collect_cases()
        root_cause = self._analyze_failures(cases)
        old = self._snapshot()
        adjusted = self._adjust_params(root_cause)
        self.params = adjusted
        self.persist_params()
        new = self._snapshot()
        detail = f"案例数={len(cases)} | 根因: {root_cause} | 参数: {self._diff(old, new)}"
        entry_id = db.log_evolution(self.name, "自我进化", detail, old, new)
        self._case_counter = 0
        self.forced_evolution = False
        return {"evolved": True, "agent": self.name, "entry_id": entry_id, "old": old, "new": new, "detail": detail}

    @staticmethod
    def _diff(old: Dict[str, float], new: Dict[str, float]) -> str:
        parts = []
        for k in sorted(set(old) | set(new)):
            ov, nv = old.get(k), new.get(k)
            if ov != nv:
                parts.append(f"{k}: {ov}→{nv}")
        return ", ".join(parts) or "无变化"

    # ---- 同步给下游 ----
    def sync_downstream(self, report: Any) -> Any:
        """统一出口：所有 report 通过 sync_downstream 传递（预留节流/审计钩子）"""
        return report

    # ---- 工具：通用 ewm 权重评分 ----
    def weighted_score(self, parts: List[tuple]) -> float:
        """parts: [(score, weight), ...] → 0~100 综合分"""
        total_w = sum(w for _, w in parts) or 1.0
        return round(sum(s * w for s, w in parts) / total_w, 2)

    @staticmethod
    def log_time() -> str:
        return time.strftime("%Y-%m-%d %H:%M:%S")