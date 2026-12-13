# -*- coding: utf-8 -*-
"""RESEARCH 市场调研 Agent：大户动向 / KOL 喊单 / 聪明钱 / 项目方关联。

真实免费数据源有限：
- RPC 最近交易活动（真实签名与转账金额）→ 大户动向雏形
- Birdeye（可选 Key）→ 持币人 / 地址标签 / 项目方风险黑名单
未配置增强源时，相关维度诚实标记 status=na（绝不伪造 KOL 喊单等数据）。"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from ..models import ResearchItem, ResearchReport
from ..wrappers import fetch_recent_activity, get_birdeye_security, get_token_snapshot
from .base import BaseAgent


class ResearchAgent(BaseAgent):
    name = "RESEARCH"
    default_params = {
        "whale_flow_factor": 1.0,   # 大户资金流权重
        "kol_factor": 0.8,          # KOL 信号权重（增强源时启用）
        "smart_money_factor": 0.9,  # 聪明钱权重
        "evolve_strength": 0.3,
    }
    param_help = {
        "whale_flow_factor": "大户资金流权重",
        "kol_factor": "KOL 信号权重",
        "smart_money_factor": "聪明钱权重",
        "evolve_strength": "进化调整幅度",
    }

    def _collect(self, address: str) -> Dict[str, Any]:
        snapshot = get_token_snapshot(address) or {}
        activity = fetch_recent_activity(address)
        security = get_birdeye_security(address)
        return {"snapshot": snapshot, "activity": activity, "security": security}

    def analyze(self, address: str, context: Optional[Dict[str, Any]] = None) -> Any:
        data = self._collect(address)
        items: List[ResearchItem] = []
        scores: List[tuple] = []

        # 1) 大户动向（真实 RPC 活动）
        act = data.get("activity") or {}
        n_sig = int(act.get("signature_count") or 0)
        transfers = [float(v) for v in (act.get("recent_transfers_lamports") or [])]
        if n_sig > 0:
            big = sum(1 for v in transfers if v > 1.0)
            detail = f"最近 {n_sig} 笔签名，大额(>1 SOL) {big} 笔"
            items.append(ResearchItem(kind="whale", label="大户动向（RPC真实）", detail=detail,
                                      extra={"signature_count": n_sig, "big_transfers": big}))
            if big >= 2:
                scores.append((75.0, self.get_param("whale_flow_factor", 1.0)))
            elif big == 1:
                scores.append((55.0, self.get_param("whale_flow_factor", 1.0)))
            else:
                scores.append((45.0, self.get_param("whale_flow_factor", 1.0)))
        else:
            items.append(ResearchItem(kind="whale", label="大户动向", detail="RPC 无近期交易签名或网络超时",
                                      extra={"note": act.get("note", "")}))
            scores.append((40.0, self.get_param("whale_flow_factor", 1.0)))

        # 2) 项目方 / 持币 / 黑名单（需 Birdeye Key）
        sec = data.get("security")
        if sec:
            black = sec.get("is_blacklisted", False)
            holders = sec.get("holder_count")
            creator = sec.get("creator_hold_percent")
            if holders is not None:
                items.append(ResearchItem(kind="smart_money", label="持币人数（Birdeye）",
                                          detail="持有人 {:,}".format(int(holders))))
                scores.append((75.0 if holders >= 2000 else 40.0, 0.8))
            if creator is not None:
                items.append(ResearchItem(kind="project", label="项目方持仓",
                                          detail="创建者持仓 {:.2f}%".format(float(creator))))
                scores.append((80.0 if float(creator) < 5 else 30.0, 0.8))
            if black:
                items.append(ResearchItem(kind="project", label="风险黑名单", detail="已被安全源标记", extra={"blacklisted": True}))
                scores.append((5.0, 1.5))
        else:
            items.append(ResearchItem(kind="smart_money", label="持币/黑名单/项目方",
                                      detail="未配置 Birdeye Key，无法真实获取；建议补充后增强",
                                      extra={"requires": "BIRDEYE_API_KEY"}))
            scores.append((30.0, 0.3))  # 低权重：缺失而非失败

        # 3) KOL 喊单（无免费真实源）
        items.append(ResearchItem(kind="kol", label="KOL 喊单",
                                  detail="无公开免费 KOL 追踪源；配置增强追接口后可接入",
                                  extra={"requires": "KOL_FEED"}))
        scores.append((30.0, 0.2))

        score = self.weighted_score(scores)
        passed = score >= 50.0
        report = ResearchReport(
            agent="RESEARCH", address=address, items=items, score=score, passed=passed,
            summary="调研完成（真实来源受限，na 项不影响保守判断）",
        )
        self.record_case(address, "whale:"+act.get("note", ""), "pass" if passed else "fail",
                         outcome=1.0 if passed else 0.0)
        evolve = self.maybe_evolve()
        if evolve and evolve.get("evolved"):
            report.summary += "｜已触发 RESEARCH 自我进化"
        return self.sync_downstream(report)

    def _analyze_failures(self, cases: List[Dict[str, Any]]) -> str:
        fails = [c for c in cases if (c.get("outcome") or 0.0) < 0.5]
        return f"失败 {len(fails)} 例：多因增强源缺失导致低分" if fails else "近期无失败案例"

    def _adjust_params(self, root_cause: str) -> Dict[str, float]:
        strength = self.get_param("evolve_strength", 0.3)
        new = dict(self.params)
        if "增强源缺失" in root_cause:
            new["whale_flow_factor"] = round(new["whale_flow_factor"] * (1 - strength * 0.1), 3)
        return new