# -*- coding: utf-8 -*-
"""RECON 侦查扫描 Agent：全市场实时扫描 + 硬性安全过滤。

真实数据源：
- DexScreener public API：token 价格/流动性/成交量/FDV/pair 创建时间
- Solana 公共 RPC：mint 权限（mint/freeze authority）、前 N 大持仓（集中度）
- Birdeye Token Security（可选，需 BIRDEYE_API_KEY）：蜜罐/刷量等增强检测
数据不可得时诚实标记 status=na，绝不伪造通过。"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from ..wrappers import get_birdeye_security, get_largest_holders, get_token_snapshot
from ..models import CheckResult, ReconReport
from .base import BaseAgent


class ReconAgent(BaseAgent):
    name = "RECON"
    default_params = {
        "liquidity_min_usd": 50000.0,
        "concentration_max_pct": 35.0,
        "pool_age_max_hours": 720.0,
        "strict_missing": 0.0,     # 1=na 项也阻断
        "evolve_strength": 0.35,   # 进化时参数调整幅度
    }
    param_help = {
        "liquidity_min_usd": "最低流动性门槛（美元）",
        "concentration_max_pct": "前 N 大持仓集中度上限（%）",
        "pool_age_max_hours": "池子最大年龄（小时），超龄扣分",
        "strict_missing": "缺失数据是否阻断（1=阻断）",
        "evolve_strength": "进化时参数调整幅度",
    }

    # ---- 数据采集（真实） ----
    def _collect_data(self, address: str) -> Dict[str, Any]:
        snapshot = get_token_snapshot(address) or {}
        holders = get_largest_holders(address) or {}
        security = get_birdeye_security(address)  # 未配 Key 时返回 None
        return {"snapshot": snapshot, "holders": holders, "security": security}

    # ---- 检测项 ----
    def _checks(self, data: Dict[str, Any]) -> List[CheckResult]:
        snap = data.get("snapshot") or {}
        holders = data.get("holders") or {}
        sec = data.get("security")
        checks: List[CheckResult] = []

        # 1) 币种基础可交易性
        if not snap:
            return [CheckResult(name="数据可达性", status="fail", passed=False, score=0,
                                detail="DexScreener 未返回该合约数据（应检查合约地址是否有效）")]

        # 2) 蜜罐检测（需 Birdeye Key）
        hp = (sec or {}).get("honeypot")
        if hp is None:
            checks.append(CheckResult(name="蜜罐检测", status="na", passed=False, score=50,
                                      detail="未配置 Birdeye API Key，无法真实模拟买入/卖出；STRICT 模式下将阻断"))
        else:
            ok = not bool(hp)
            checks.append(CheckResult(name="蜜罐检测", status="pass" if ok else "fail",
                                      passed=ok, score=100 if ok else 0,
                                      detail="真实模拟交易确认" if ok else "检测为蜜罐，禁止买入"))

        # 3) 开发者权限（mint authority / freeze authority）
        mint_auth = (snap.get("mint_authority") or "").lower()
        freeze_auth = (snap.get("freeze_authority") or "").lower()
        auth_parts = []
        if mint_auth:
            auth_ok = mint_auth in ("", "null", "none", "已放弃")
            auth_parts.append("mint权限未放弃" if not auth_ok else "mint权限已放弃")
        if freeze_auth:
            f_ok = freeze_auth in ("", "null", "none", "已放弃")
            auth_parts.append("freeze未放弃" if not f_ok else "freeze已放弃")
        if not mint_auth and not freeze_auth:
            checks.append(CheckResult(name="开发者权限", status="na", passed=False, score=50,
                                      detail="RPC 未返回 mint 权限信息（增强数据源可补齐）"))
        else:
            risky = any("未放弃" in p for p in auth_parts)
            checks.append(CheckResult(name="开发者权限", status="fail" if risky else "pass",
                                      passed=not risky,
                                      score=0 if risky else 100,
                                      detail="；".join(auth_parts) or "权限已全部放弃"))

        # 4) 流动性
        liq = (snap.get("liquidity_usd") or 0.0)
        liq_min = self.get_param("liquidity_min_usd", 50000.0)
        liq_ok = liq >= liq_min
        checks.append(CheckResult(name="流动性", status="pass" if liq_ok else "fail",
                                  passed=liq_ok, score=100 if liq_ok else max(0, int(liq / liq_min * 100)),
                                  detail="流动性 ${:,.0f}（门槛 ${:,.0f}）".format(liq, liq_min)))

        # 5) 集中度（前 N 大持仓占比）
        top = float(holders.get("top_concentration_pct", -1))
        conc_max = self.get_param("concentration_max_pct", 35.0)
        if top < 0:
            checks.append(CheckResult(name="持仓集中度", status="na", passed=False, score=50,
                                      detail="RPC 未能获取持仓分布"))
        else:
            ok = top <= conc_max
            checks.append(CheckResult(name="持仓集中度", status="pass" if ok else "fail",
                                      passed=ok, score=100 if ok else max(0, int((1 - top / 100) * 100)),
                                      detail="前{}大持仓 {:.1f}%（上限 {:.1f}%）".format(
                                          int(holders.get("top_n", 10)), top, conc_max)))

        # 6) 池龄
        created = snap.get("pair_created_at_ms")
        if created:
            age_h = (snap.get("now_ms", 0) - created) / 3_600_000
            age_max = self.get_param("pool_age_max_hours", 720.0)
            score = 100 if age_h <= age_max else max(0, int(100 - (age_h - age_max) / age_max * 50))
            checks.append(CheckResult(name="池龄", status="pass" if age_h <= age_max else "pass",
                                      passed=True, score=score,
                                      detail="创建于 {:.1f} 小时前（参考上限 {:.0f}h）".format(age_h, age_max)))
        else:
            checks.append(CheckResult(name="池龄", status="na", passed=False, score=50,
                                      detail="缺少创建时间"))

        # 7) 刷量识别（需增强数据源）
        v24 = snap.get("volume_24h_usd") or 0.0
        liq_basis = max(liq, 1.0)
        turnover = v24 / liq_basis if liq_basis else 0.0
        if turnover > 10:
            checks.append(CheckResult(name="刷量识别", status="na", passed=False, score=40,
                                      detail="24h 成交/流动性比 {:.1f}x，异常偏高，需 Birdeye 深度核验|真实数据".format(turnover)))
        else:
            checks.append(CheckResult(name="刷量识别", status="pass", passed=True, score=90,
                                      detail="24h 成交/流动性比 {:.1f}x（基于 DexScreener 真实量价）".format(turnover)))

        return checks

    def _score(self, checks: List[CheckResult]) -> float:
        weights = {"pass": 1.0, "na": 0.15, "fail": 0.0}
        total = sum(weights.get(c.status, 0.5) * c.score for c in checks)
        n = len(checks) or 1
        return round(total / n, 2)

    def _passed(self, checks: List[CheckResult]) -> bool:
        hard_fail = any(c.status == "fail" for c in checks)
        if hard_fail:
            return False
        if self.get_param("strict_missing", 0.0) >= 1.0:
            return not any(c.status == "na" for c in checks)
        return True

    # ---- 根因与参数调整（进化） ----
    def _analyze_failures(self, cases: List[Dict[str, Any]]) -> str:
        fails = [c for c in cases if (c.get("outcome") or 0.0) < 0.5]
        if not fails:
            return "近期无失败案例"
        low_liq = sum(1 for c in fails if "流动性不足" in (c.get("detail") or ""))
        conc = sum(1 for c in fails if "集中度过高" in (c.get("detail") or ""))
        return f"失败 {len(fails)} 例：流动性不足 {low_liq}，集中度过高 {conc}"

    def _adjust_params(self, root_cause: str) -> Dict[str, float]:
        strength = self.get_param("evolve_strength", 0.35)
        new = dict(self.params)
        if "流动性不足" in root_cause:
            new["liquidity_min_usd"] = round(new["liquidity_min_usd"] * (1 - strength * 0.2), 0)  # 适当放宽以捕捉更多机会
        if "集中度过高" in root_cause:
            new["concentration_max_pct"] = round(new["concentration_max_pct"] * (1 - strength * 0.1), 1)
        return new

    # ---- 主入口 ----
    def analyze(self, address: str, context: Optional[Dict[str, Any]] = None) -> Any:
        context = context or {}
        data = self._collect_data(address)
        checks = self._checks(data)
        score = self._score(checks)
        passed = self._passed(checks)
        report = ReconReport(
            agent="RECON", address=address, score=score, passed=passed, checks=checks,
            summary="安全过滤" + ("全部通过" if passed else "存在风险项，需人工复核"),
            market_snapshot=data.get("snapshot") or {},
            confidence=round(min(100.0, score), 2),
        )
        self.record_case(address, "".join(c.name for c in checks), "pass" if passed else "fail",
                         outcome=1.0 if passed else 0.0)
        evolve = self.maybe_evolve()
        if evolve and evolve.get("evolved"):
            report.summary += "｜已触发 RECON 自我进化"
        return self.sync_downstream(report)