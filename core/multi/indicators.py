# -*- coding: utf-8 -*-
"""技术指标：EMA / 量比 / 对称结构 / 回归与趋势"""
from __future__ import annotations

import math
from typing import Any, Dict, List, Optional


def ema_series(values: List[float], period: int) -> List[float]:
    """EMA 序列"""
    if not values:
        return []
    k = 2 / (period + 1)
    out: List[float] = []
    prev = values[0]
    for v in values:
        prev = v * k + prev * (1 - k)
        out.append(prev)
    return out


def ema_last(values: List[float], period: int) -> Optional[float]:
    s = ema_series(values, period)
    return s[-1] if s else None


def sma(values: List[float], period: int) -> Optional[float]:
    if len(values) < period:
        return None
    return sum(values[-period:]) / period


def volume_ratio(current: float, baseline: float) -> float:
    """量比 = 当前成交量 / 基准成交量；0 基准时回退 1.0"""
    if baseline <= 0:
        return 1.0
    return current / baseline


def detect_symmetry(values: List[float], window: int = 12) -> Dict[str, Any]:
    """对称结构近似检测：
    - 对称回调：近期上行段之后回调幅度接近前段涨幅的一半/全幅
    - 对称双底：当期低点与一段前的低点接近（幅度差 < 阈值）
    输入为最新的价格序列（真实价格），返回结构说明与强度。
    """
    if not values or len(values) < window + 2:
        return {"detected": False, "kind": "none", "ratio": 0.0, "detail": "数据不足"}
    seg = values[-window:]
    lo = min(seg)
    hi = max(seg)
    last = values[-1]
    ratio = abs(last - lo) / (hi - lo) if hi > lo else 0.0
    # 双底：最近 12 点内存在两个低点且第二次位于序列中部之后
    lo_idx = seg.index(lo)
    if lo_idx <= len(seg) - 3:
        tail = seg[lo_idx + 1:]
        lo2_idx = tail.index(min(tail))
        if lo2_idx > 0:
            diff = abs(min(tail) - lo) / (hi - lo) if hi > lo else 0.0
            if diff < 0.12:
                return {"detected": True, "kind": "double_bottom", "ratio": round(diff, 3),
                        "detail": "近似双底，两低点幅度差 {:.1f}%".format(diff * 100)}
    # 对称回调：从最高点回调幅度 ≈ 上行动幅一半
    if ratio is not None and 0.42 < ratio < 0.58:
        return {"detected": True, "kind": "symmetry_pullback", "ratio": round(ratio, 3),
                "detail": "回调幅 {:.0f}% 接近对称位".format(ratio * 100)}
    return {"detected": False, "kind": "none", "ratio": round(ratio, 3), "detail": "未检测到显著对称结构"}


def trend_by_changes(changes: Dict[str, float]) -> str:
    """基于 DexScreener priceChange 分布判断趋势：up / down / neutral"""
    if not changes:
        return "neutral"
    keys = ["m5", "m15", "m30", "h1", "h6", "h24"]
    vals = [changes[k] for k in keys if k in changes]
    if not vals:
        return "neutral"
    weights = [1, 1.5, 2, 3, 4, 5][-len(vals):]
    weighted = sum(v * w for v, w in zip(vals, weights)) / sum(weights)
    if weighted > 1.0:
        return "up"
    if weighted < -1.0:
        return "down"
    return "neutral"