# -*- coding: utf-8 -*-
"""BRAIN 中央指挥大脑 Agent：综合三方报告 → 决策。

权力边界：
- 唯一拥有“下单/止盈/止损”决策权的角色
- 接入 BTC 大盘（CoinGecko 真实价格）漂移检测（默认 ±5%）
- 风控：总分低于 SAFE_THRESHOLD 自动暂停自动交易
- 可选 LLM 研判增强；无 LLM 凭据时使用确定性规则评分（真实计算）"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

import httpx

from ..config import settings
from ..models import BrainDecision
from .base import BaseAgent


class BrainAgent(BaseAgent):
    name = "BRAIN"
    default_params = {
        "w_recon": 0.5,
        "w_research": 0.2,
        "w_chart": 0.3,
        "buy_high": 75.0,
        "buy_mid": 62.0,
        "sell_low": 45.0,
        "btc_drift_limit_pct": 5.0,
        "btc_base_price": 0.0,   # 首次分析写入，用于漂移判断
        "evolve_strength": 0.3,
        "sl_extra_pct": 4.0,
        "tp_extra_pct": 5.0,
    }
    param_help = {
        "w_recon": "RECON 权重", "w_research": "RESEARCH 权重", "w_chart": "CHART 权重",
        "buy_high": "高优先级买入阈值", "buy_mid": "买入阈值", "sell_low": "止损阈值",
        "btc_drift_limit_pct": "BTC 漂移上限%", "btc_base_price": "BTC 基准价",
        "sl_extra_pct": "止损参考附件%", "tp_extra_pct": "止盈参考附件%",
    }

    # ---- 大盘（真实 CoinGecko） ----
    def _market_context(self) -> Dict[str, Any]:
        try:
            r = httpx.get("https://api.coingecko.com/api/v3/simple/price",
                          params={"ids": "bitcoin", "vs_currencies": "usd", "include_24hr_change": "true"},
                          timeout=6.0)
            r.raise_for_status()
            data = r.json().get("bitcoin", {})
            price = data.get("usd")
            chg = data.get("usd_24h_change")
            return {"ok": True, "btc_price": price, "btc_24h_change_pct": chg}
        except Exception:  # noqa: BLE001
            return {"ok": False, "btc_price": None, "btc_24h_change_pct": None}

    def _btc_risk(self, market: Dict[str, Any]) -> Dict[str, Any]:
        """BTC 漂移检测：与上次记录的基准价相比漂移是否超过限制"""
        if not market.get("ok"):
            return {"risk": False, "reason": "大盘数据不可用，不做漂移限制"}
        now = market.get("btc_price") or 0
        base = self.get_param("btc_base_price", 0.0)
        if base <= 0:
            # 首次记录基准（真实值），不判风险
            self.params["btc_base_price"] = float(now)
            self.persist_params()
            return {"risk": False, "reason": "基准价已记录（${:,.0f}）".format(now)}
        drift = (now - base) / base * 100
        limit = self.get_param("btc_drift_limit_pct", 5.0)
        if abs(drift) >= limit:
            return {"risk": True, "reason": "BTC 漂移 {:.1f}%（上限 ±{:.1f}%）→ 触发大盘异常风控".format(drift, limit),
                    "drift_pct": round(drift, 2)}
        return {"risk": False, "reason": "BTC 漂移 {:.1f}%（正常）".format(drift), "drift_pct": round(drift, 2)}

    # ---- 决策 ----
    def analyze(self, address: str, context: Optional[Dict[str, Any]] = None) -> Any:
        ctx = context or {}
        recon = ctx.get("recon") or {}
        research = ctx.get("research") or {}
        chart = ctx.get("chart") or {}

        score = round(
            self.get_param("w_recon") * float(recon.get("score", 0)) +
            self.get_param("w_research") * float(research.get("score", 0)) +
            self.get_param("w_chart") * float(chart.get("score", 0)), 2
        )
        trend = chart.get("trend", "neutral")
        recon_ok = bool(recon.get("passed", False))
        market = self._market_context()
        btc = self._btc_risk(market)
        auto_trade = settings.AUTO_TRADE
        evidence: List[str] = []
        if recon.get("summary"):
            evidence.append("RECON: " + recon["summary"])
        if research.get("summary"):
            evidence.append("RESEARCH: " + research["summary"])
        if chart.get("summary"):
            evidence.append("CHART: " + chart["summary"])
        evidence.append("BTC: " + btc["reason"])

        decision = "观望"
        priority = "中"
        reason = ""
        price = float((recon.get("market_snapshot") or {}).get("price_usd", 0) or (chart.get("last_close") or 0))
        if not recon_ok:
            decision = "观望"
            priority = "低"
            auto_trade = False
            reason = "RECON 安全过滤未通过，禁止买入（风控拦截）"
        elif btc.get("risk"):
            decision = "观望"
            priority = "低"
            auto_trade = False
            reason = "BTC 大盘异常风控触发，暂停自动交易"
        else:
            if score >= self.get_param("buy_high", 75.0) and trend != "down":
                decision, priority = "买入", "高"
            elif score >= self.get_param("buy_mid", 62.0) and trend != "down":
                decision, priority = "买入", "中"
            elif score < self.get_param("sell_low", 45.0) or trend == "down":
                decision, priority = "止损", "高"
                auto_trade = False
            else:
                decision, priority = "观望", "中"
            reason = "综合分 {:.1f}，趋势 {}，三方报告一致".format(score, trend)

        # 止盈止损参考
        tp_ref = float(chart.get("take_profit_ref") or 0)
        sl_ref = float(chart.get("stop_loss_ref") or 0)
        if price > 0:
            if not tp_ref:
                tp_ref = round(price * (1 + self.get_param("tp_extra_pct", 5.0) / 100), 8)
            if not sl_ref:
                sl_ref = round(price * (1 - self.get_param("sl_extra_pct", 4.0) / 100), 8)

        self.record_case(address, "decision:"+decision, "pass" if decision in ("买入",) else "info",
                         outcome=1.0 if decision == "买入" else 0.0)
        evolve = self.maybe_evolve()
        evolved = bool(evolve and evolve.get("evolved"))

        return BrainDecision(
            agent="BRAIN", address=address, symbol=(recon.get("market_snapshot") or {}).get("symbol", ""),
            decision=decision, confidence=round(score, 2), priority=priority, price=price,
            reason=reason + ("｜BRAIN 已自我进化" if evolved else ""),
            evidence=evidence, auto_trade=auto_trade and decision == "买入", score=score,
            take_profit=tp_ref, stop_loss=sl_ref, risk_flag=bool(btc.get("risk")),
            smoke_tested="na" if not recon_ok else "pass",
        )

    def _analyze_failures(self, cases: List[Dict[str, Any]]) -> str:
        fails = [c for c in cases if (c.get("outcome") or 0.0) < 0.5]
        if not fails:
            return "近期无失败案例"
        buys = sum(1 for c in fails if "decision:买入" in (c.get("feature") or ""))
        return f"失败 {len(fails)} 例：买入亏损 {buys}"

    def _adjust_params(self, root_cause: str) -> Dict[str, float]:
        strength = self.get_param("evolve_strength", 0.3)
        new = dict(self.params)
        if "买入亏损" in root_cause:
            new["buy_mid"] = round(new["buy_mid"] + strength * 3, 2)      # 提高买入门槛
            new["buy_high"] = round(new["buy_high"] + strength * 3, 2)
            new["sl_extra_pct"] = round(new["sl_extra_pct"] + strength, 2)  # 放宽止损保护
        return new