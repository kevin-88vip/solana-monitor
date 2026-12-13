# -*- coding: utf-8 -*-
"""
综合分析模块
============
把「行情快照 + 多周期 K 线 + 持有人 + 自动检索」汇总成指标体系，
并产出：
1) 规则引擎评分（0-100，含置信度）—— 无 LLM Key 时作为唯一『AI建议』来源
2) 结构化建议卡（买入/观察/卖出/止损；入场/止盈/止损点位；优先级；理由）
规则建议永远不会被 Mock：它是纯计算、可复现的基线。
"""
from __future__ import annotations

import time
from typing import Any, Dict, List, Optional

import numpy as np

from core import indicators


# ---------------------------------------------------------------------------
# 指标汇总
# ---------------------------------------------------------------------------
def build_metrics(snapshot: Dict[str, Any], ohlcv_map: Dict[str, "pd.DataFrame"],
                  holders: Optional[Dict[str, Any]] = None,
                  research: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """
    汇总所有来源，构造统一指标结构。
    """
    price = snapshot.get("price_usd") or 0.0
    liquidity = snapshot.get("liquidity_usd") or 0.0
    mcap = snapshot.get("market_cap") or 0.0
    vol_h24 = snapshot.get("volume_h24") or 0.0

    # 量能（多周期）
    tf_vol = indicators.multi_tf_volume(ohlcv_map)

    # 对称结构（取 1h 或 15m K 线识别）
    structure_df = ohlcv_map.get("1h")
    if structure_df is None or structure_df.empty:
        structure_df = ohlcv_map.get("15m")
    structure = indicators.detect_symmetry(structure_df) if structure_df is not None and not structure_df.empty else indicators.detect_symmetry(None)

    # 风险因子
    risks = _eval_risks(snapshot, holders, structure, research)

    score, reasons = _score(snapshot, tf_vol, structure, holders, risks)

    return {
        "price": price,
        "market_cap": mcap,
        "liquidity_usd": liquidity,
        "volume_h24": vol_h24,
        "price_change": {
            "m5": snapshot.get("price_change_m5"),
            "h1": snapshot.get("price_change_h1"),
            "h6": snapshot.get("price_change_h6"),
            "h24": snapshot.get("price_change_h24"),
        },
        "volume_tf": tf_vol,
        "structure": structure,
        "holders": holders or {},
        "risks": risks,
        "score": score,          # {"total": 0-100, "components": {...}}
        "reasons": reasons,
        "age_hours": _age_hours(snapshot.get("pair_created_at")),
        "official": snapshot.get("official") or {},
    }


def _age_hours(created_at_ts: Optional[int]) -> Optional[float]:
    if not created_at_ts:
        return None
    return (time.time() - created_at_ts / 1000.0) / 3600.0 if created_at_ts > 10**12 else (time.time() - created_at_ts) / 3600.0


def _eval_risks(snapshot: Dict[str, Any], holders: Optional[Dict[str, Any]],
                structure: Dict[str, Any], research: Optional[Dict[str, Any]]) -> List[Dict[str, Any]]:
    risks: List[Dict[str, Any]] = []
    liq = snapshot.get("liquidity_usd") or 0.0
    if liq and liq < 20_000:
        risks.append({"level": "high", "code": "low_liquidity", "text": f"流动性极低（${liq:,.0f}），滑点与砸盘风险高"})
    elif liq and liq < 100_000:
        risks.append({"level": "mid", "code": "thin_liquidity", "text": f"流动性偏低（${liq:,.0f}），大额进出需谨慎"})

    if holders:
        conc = holders.get("concentration_top10")
        if conc is not None and conc > 60:
            risks.append({"level": "high", "code": "concentrated", "text": f"前10大户持仓占比 {conc:.0f}%，高度控盘风险"})
        elif conc is not None and conc > 35:
            risks.append({"level": "mid", "code": "semi_concentrated", "text": f"前10大户持仓占比 {conc:.0f}%，存在控盘嫌疑"})

    if structure.get("contracting") and structure.get("pattern") in ("symmetrical_triangle", "squeeze"):
        risks.append({"level": "info", "code": "breakout_pending", "text": "波动收敛，临近方向选择（突破/假突破风险并存）"})

    age = _age_hours(snapshot.get("pair_created_at"))
    if age is not None and age < 24:
        risks.append({"level": "mid", "code": "new_token", "text": f"上线不足24小时（{age:.1f}h），早期剧烈波动与跑路风险高"})

    if research:
        insider = research.get("insider_flags") or []
        for flag in insider[:4]:
            risks.append({"level": flag.get("level", "mid"), "code": "insider", "text": flag.get("text", "")})
    return risks


# ---------------------------------------------------------------------------
# 规则评分（0-100）
# ---------------------------------------------------------------------------
def _score(snapshot: Dict[str, Any], tf_vol: Dict[str, Dict[str, Any]],
           structure: Dict[str, Any], holders: Optional[Dict[str, Any]],
           risks: List[Dict[str, Any]]) -> tuple[Dict[str, Any], List[str]]:
    reasons: List[str] = []
    comp: Dict[str, float] = {}

    # 1) 流动性分（0-25）
    liq = snapshot.get("liquidity_usd") or 0.0
    liq_score = min(25.0, liq / 200_000 * 25.0)
    if liq >= 200_000:
        reasons.append(f"流动性充足（${liq:,.0f}）")
    comp["liquidity"] = round(liq_score, 1)

    # 2) 量能分（0-20）：结合 24h 成交量与量比
    vol_score = 0.0
    if snapshot.get("volume_h24"):
        vol_score += min(10.0, (snapshot.get("volume_h24") or 0) / 500_000 * 10.0)
    max_ratio = max([(tf_vol.get(tf) or {}).get("volume_ratio") or 0 for tf in ["5m", "15m", "30m", "1h", "4h"]] or [0])
    if max_ratio >= 2:
        vol_score += 10.0
        reasons.append(f"出现量能异动（最大量比 {max_ratio:.1f}x）")
    elif max_ratio >= 1.2:
        vol_score += 5.0
    comp["volume"] = round(vol_score, 1)

    # 3) 趋势/动量分（0-20）：短期与中期涨跌幅
    mom = 0.0
    chg_h1 = snapshot.get("price_change_h1")
    chg_h6 = snapshot.get("price_change_h6")
    chg_h24 = snapshot.get("price_change_h24")
    if chg_h1 is not None:
        mom += max(-7.0, min(7.0, chg_h1))
    if chg_h6 is not None:
        mom += max(-7.0, min(7.0, chg_h6))
    if chg_h24 is not None:
        mom += max(-6.0, min(6.0, chg_h24))
    mom_score = max(0.0, min(20.0, mom))
    comp["momentum"] = round(mom_score, 1)

    # 4) 结构分（0-15）：对称三角/突破结构加分
    struct_score = 0.0
    if structure.get("pattern") == "symmetrical_triangle":
        struct_score += 10.0 + min(5.0, (structure.get("symmetry_score") or 0) * 10.0)
        reasons.append("识别到对称三角结构")
    elif structure.get("pattern") in ("squeeze", "triangle"):
        struct_score += 6.0
        reasons.append("识别到收敛结构，关注突破")
    comp["structure"] = round(struct_score, 1)

    # 5) 持有人健康分（0-20）
    holder_score = 0.0
    if holders:
        conc = holders.get("concentration_top10")
        if conc is not None:
            if conc <= 25:
                holder_score = 20.0
            elif conc <= 40:
                holder_score = 14.0
            elif conc <= 60:
                holder_score = 7.0
            else:
                holder_score = 2.0
        holder_score -= _holder_penalty(holders)
    comp["holders"] = round(max(0.0, holder_score), 1)

    # 风险扣分
    risk_penalty = {"high": 8.0, "mid": 4.0, "info": 1.0}
    penalty = sum(risk_penalty.get(r["level"], 1.0) for r in risks if r.get("level") in risk_penalty)
    total = max(0.0, min(100.0, liq_score + vol_score + mom_score + struct_score + holder_score - penalty))

    high_risk = any(r.get("level") == "high" for r in risks)
    total = min(total, 62.0) if high_risk else total  # 高危形态封顶

    return {
        "total": round(total, 1),
        "components": comp,
        "max_volume_ratio": round(max_ratio, 2),
        "high_risk": high_risk,
    }, reasons


def _holder_penalty(holders: Dict[str, Any]) -> float:
    top1 = holders.get("top_holders") or []
    if not top1:
        return 0.0
    pct1 = top1[0].get("pct") or 0.0
    if pct1 > 30:
        return 6.0
    if pct1 > 15:
        return 3.0
    return 0.0


# ---------------------------------------------------------------------------
# 规则建议（结构化建议卡）
# ---------------------------------------------------------------------------
def rule_advice(metrics: Dict[str, Any], snapshot: Dict[str, Any]) -> Dict[str, Any]:
    """
    基于规则引擎产出一张与 LLM 同构的建议卡，字段与 ai_advisor 对齐：
    action: buy / watch / sell / stop
    entry / take_profit / stop_loss / priority(1-5) / confidence(0-1) / reason / strategy
    """
    price = metrics.get("price") or 0.0
    score = (metrics.get("score") or {}).get("total") or 0.0
    risks = metrics.get("risks") or []
    structure = metrics.get("structure") or {}
    support = structure.get("support_price") or price * 0.95
    resistance = structure.get("resistance_price") or price * 1.05
    chg_h1 = (metrics.get("price_change") or {}).get("h1") or 0.0
    liq = metrics.get("liquidity_usd") or 0.0
    high_risk = (metrics.get("score") or {}).get("high_risk") or False

    reasons = list(metrics.get("reasons") or [])
    if not reasons:
        reasons.append("规则引擎基线：多项指标进入观察区间")

    # 决策逻辑
    if score >= 70 and not high_risk and liq >= 30_000:
        action = "buy"
        priority = 1
        reasons.append("综合评分 ≥70 且无明显高危项，具备短线试仓条件")
    elif score >= 60 and not high_risk:
        action = "watch"
        priority = 2
        reasons.append("综合评分 60-70，等待回调/确认信号")
    elif high_risk or score < 40:
        action = "stop" if price and support and price < support * 1.02 else "sell"
        priority = 4 if action == "stop" else 3
        reasons.append("风险因子累积或评分走弱，建议规避或减仓")
    else:
        action = "watch"
        priority = 3
        reasons.append("指标中性，等待更明确的方向")

    # 点位（保守假设）
    entry = round(price, 12)
    stop_loss = round(support * 0.95, 12) if support and price > support * 0.93 else round(price * 0.90, 12)
    take_profit = round(resistance, 12) if resistance and resistance > price else round(price * 1.25, 12)
    mid_tp = round(price * 1.15, 12)

    # 信心度
    confidence = round(min(0.85, max(0.35, (score - 40) / 100 + 0.3)), 2)
    if high_risk:
        confidence = round(confidence * 0.6, 2)

    # 策略描述
    strategy = (f"区间 {support:.8g} ~ {resistance:.8g}；"
                f"突破 {resistance:.8g} 放量追入（TP1 {mid_tp:.8g} / TP2 {take_profit:.8g}），"
                f"跌破 {stop_loss:.8g} 无条件止损")

    return {
        "source": "rule_engine",
        "action": action,
        "entry": entry,
        "take_profit": take_profit,
        "stop_loss": stop_loss,
        "priority": priority,
        "confidence": confidence,
        "reason": "；".join(reasons[:8]),
        "strategy": strategy,
        "score": score,
        "chg_h1": chg_h1,
    }