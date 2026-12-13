# -*- coding: utf-8 -*-
"""策略文本学习（接口二）：用户喂入策略 → 提取结构化参数 → 写入知识库并影响 BRAIN"""
from __future__ import annotations

import re
from typing import Any, Dict, List

from . import db


def extract_number(text: str) -> Optional[float]:
    m = re.search(r"(\d+(?:\.\d+)?)", text.replace("%", ""))
    return float(m.group(1)) if m else None


def learn_strategy(text: str) -> Dict[str, Any]:
    text = (text or "").strip()
    if not text:
        raise ValueError("text required")
    db.init_db()

    params: Dict[str, float] = {}
    learns: List[str] = []

    # 止盈 / 止损
    tp = re.search(r"止盈[^0-9]*([\d.]+)%?", text)
    sl = re.search(r"止损[^0-9]*([\d.]+)%?", text)
    if tp:
        params["tp_extra_pct"] = float(tp.group(1))
        learns.append(f"止盈 {tp.group(1)}%")
    if sl:
        params["sl_extra_pct"] = float(sl.group(1))
        learns.append(f"止损 {sl.group(1)}%")

    # 仓位（百分比或法币额度 → 暂存 teach_* 参数）
    pos = re.search(r"仓位[^0-9]*([\d.]+)\s*%?", text)
    if pos:
        params["teach_position_pct"] = float(pos.group(1))
        learns.append(f"仓位 {pos.group(1)}%")

    # 买入条件关键词（影响买入阈值方向）
    if re.search(r"(放量|量能|突破|上攻|新高)", text):
        params["teach_momentum_bias"] = 1.0
        learns.append("动量偏多（放量/突破）")
    if re.search(r"(企稳|回落|缩量|回调到位|支撑)", text):
        params["teach_dip_bias"] = 1.0
        learns.append("回调偏多（企稳/支撑）")

    # 监控周期
    tf = re.search(r"(5m|15m|30m|1h|4h|1d|5分|15分|60分|1小时|4小时)", text)
    if tf:
        params["teach_timeframe"] = {"5m": 5, "5分": 5, "15m": 15, "30m": 30, "1h": 60, "60分": 60,
                                     "1小时": 60, "4h": 240, "4小时": 240, "1d": 1440}.get(tf.group(1), 15)
        learns.append(f"监控周期 {tf.group(1)}")

    if not params:
        raise ValueError("未从策略文本中提取到可学习参数（示例：'放量突破买入，止盈 30%，止损 8%，仓位 5%'）")

    # 写入 STRATEGY 参数（并可影响 BRAIN 的 tp/sl）
    db.set_params("STRATEGY", params)
    if "tp_extra_pct" in params:
        cur = db.get_params("BRAIN", {})
        cur["tp_extra_pct"] = params["tp_extra_pct"]
        db.set_params("BRAIN", cur)
    if "sl_extra_pct" in params:
        cur = db.get_params("BRAIN", {})
        cur["sl_extra_pct"] = params["sl_extra_pct"]
        db.set_params("BRAIN", cur)

    db.log_evolution("STRATEGY", "策略学习", "从文本学习：" + "；".join(learns), {}, params)

    return {"learned": True, "params": params, "learns": learns,
            "applied_to": ["BRAIN"] if ("tp_extra_pct" in params or "sl_extra_pct" in params) else []}