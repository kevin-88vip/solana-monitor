# -*- coding: utf-8 -*-
"""CHART 图表分析 Agent：多周期真实 K 线 → EMA 关系 / 量能 / 对称结构 / 趋势。

数据源：
- GeckoTerminal 公开 OHLC（15m/1h 聚合真实 K 线）
- DexScreener 多周期 priceChange（加权趋势）
K 线不可得时诚实标记 na，不伪造 OHLC。"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from ..indicators import detect_symmetry, ema_last, ema_series, sma, trend_by_changes
from ..models import ChartReport
from ..wrappers import fetch_ohlcv, get_token_snapshot
from .base import BaseAgent

_OHLC_TIMEFRAMES = [
    ("15m", "minute", 15),
    ("1h", "minute", 60),
    ("4h", "hour", 4),
]


class ChartAgent(BaseAgent):
    name = "CHART"
    default_params = {
        "ema_short": 20.0,
        "ema_long": 50.0,
        "volume_ratio_threshold": 1.2,  # 量比阈值
        "trend_weight": 0.4,
        "struct_weight": 0.3,
        "vol_weight": 0.3,
        "evolve_strength": 0.3,
    }
    param_help = {
        "ema_short": "短 EMA 周期",
        "ema_long": "长 EMA 周期",
        "volume_ratio_threshold": "量能放大阈值",
        "trend_weight": "趋势权重",
        "struct_weight": "结构权重",
        "vol_weight": "量能权重",
        "evolve_strength": "进化调整幅度",
    }

    def _collect(self, address: str) -> Dict[str, Any]:
        snap = get_token_snapshot(address) or {}
        pool = (snap or {}).get("pool_address", "")
        ohlcv = {}
        for label, tf, agg in _OHLC_TIMEFRAMES:
            rows = fetch_ohlcv(pool, timeframe=tf, aggregate=agg, limit=200) if pool else []
            if rows:
                ohlcv[label] = rows
        return {"snapshot": snap, "ohlcv": ohlcv}

    def _analyze_tf(self, rows: List[Dict[str, Any]], timeframe: str) -> Dict[str, Any]:
        if not rows:
            return {"timeframe": timeframe, "status": "na", "detail": "K线不可得（GeckoTerminal 未收录该池）"}
        closes = [r["close"] for r in rows]
        volumes = [r["volume"] for r in rows]
        short = int(self.get_param("ema_short", 20))
        long = int(self.get_param("ema_long", 50))
        ema_s = ema_series(closes, short)
        ema_l = ema_series(closes, long)
        cur = closes[-1]
        above = ema_s[-1] > ema_l[-1]
        ema_rel = "多头排列" if above else "空头排列"
        ref = sum(volumes[-6:]) / 6 if len(volumes) >= 6 else (volumes[0] if volumes else 0)
        vratio = round(volumes[-1] / ref, 2) if ref else 0.0
        sym = detect_symmetry(closes, window=12)
        return {
            "timeframe": timeframe, "status": "pass", "detail": "",
            "last_close": cur, "ema_short": round(ema_s[-1], 8), "ema_long": round(ema_l[-1], 8),
            "ema_relation": ema_rel, "above_ema": above,
            "volume_ratio": vratio, "symmetry": sym,
        }

    def analyze(self, address: str, context: Optional[Dict[str, Any]] = None) -> Any:
        data = self._collect(address)
        snap = data.get("snapshot") or {}
        ohlcv = data.get("ohlcv") or {}

        tfs: List[Dict[str, Any]] = []
        for label, _, _ in _OHLC_TIMEFRAMES:
            tfs.append(self._analyze_tf(ohlcv.get(label) or [], label))

        trend = trend_by_changes((snap or {}).get("price_change") or {})
        # 主时间框架（有数据的最大周期）
        valid = [t for t in tfs if t.get("status") == "pass"]
        if valid:
            main_tf = valid[-1]  # 最大的周期（4h/1h/15m）
        else:
            main_tf = tfs[0]

        vratio_main = float(main_tf.get("volume_ratio") or 0.0)
        vthreshold = self.get_param("volume_ratio_threshold", 1.2)
        vol_score = 100.0 if vratio_main >= vthreshold else max(0.0, 100.0 * (vratio_main / vthreshold))

        trend_score = {"up": 80.0, "neutral": 55.0, "down": 25.0}.get(trend, 50.0)
        struct = main_tf.get("symmetry") or {"detected": False}
        struct_score = 85.0 if struct.get("detected") else 50.0

        score = round(self.get_param("trend_weight") * trend_score +
                      self.get_param("struct_weight") * struct_score +
                      self.get_param("vol_weight") * vol_score, 2)
        passed = score >= 55.0

        # 止盈止损参考（基于 EMA 与最近波动）
        closes = [r["close"] for r in (ohlcv.get(main_tf.get("timeframe")) or [])] if main_tf.get("timeframe") in ohlcv else []
        atr_ref = 0.0
        if len(closes) >= 5:
            atr_ref = max(closes) - min(closes[-5:])
            atr_ref /= (max(closes[-5:]) or 1)

        report = ChartReport(
            agent="CHART", address=address, timeframe=main_tf.get("timeframe", "15m"),
            trend=trend, ema_relation=str(main_tf.get("ema_relation") or "未知"),
            volume_ratio=vratio_main, symmetry=struct, score=score, passed=passed,
            summary="K线分析：趋势{}｜{}{}｜量比 {:.2f}｜对称结构 {}".format(
                trend, "多头" if main_tf.get("ema_relation") == "多头排列" else "偏空",
                main_tf.get("timeframe", ""), vratio_main, "有" if struct.get("detected") else "无"),
        )
        # 保存 tp/sl 参考到 context（BRAIN 读取）
        report_dict = report.model_dump()
        report_dict["take_profit_ref"] = round((main_tf.get("last_close", 0) or 0) * (1 + 0.05 + atr_ref), 8) if main_tf.get("last_close") else 0
        report_dict["stop_loss_ref"] = round((main_tf.get("last_close", 0) or 0) * (1 - 0.04 - atr_ref), 8) if main_tf.get("last_close") else 0
        report_dict["chart_data"] = {k: ohlcv.get(k) for k in ohlcv}

        self.record_case(address, f"trend:{trend}", "pass" if passed else "fail", outcome=1.0 if passed else 0.0)
        evolve = self.maybe_evolve()
        if evolve and evolve.get("evolved"):
            report_dict["summary"] += "｜已触发 CHART 自我进化"

        # 直接返回 dict（与 RECON 的模型对象不同，BRAIN 统一用 dict 读取）
        return self.sync_downstream(report_dict)  # type: ignore[return-value]

    def _analyze_failures(self, cases: List[Dict[str, Any]]) -> str:
        fails = [c for c in cases if (c.get("outcome") or 0.0) < 0.5]
        if not fails:
            return "近期无失败案例"
        down = sum(1 for c in fails if "trend:down" in (c.get("feature") or ""))
        return f"失败 {len(fails)} 例：其中下行趋势 {down}"

    def _adjust_params(self, root_cause: str) -> Dict[str, float]:
        strength = self.get_param("evolve_strength", 0.3)
        new = dict(self.params)
        if "下行趋势" in root_cause:
            new["trend_weight"] = round(min(0.6, new["trend_weight"] + strength * 0.05), 3)
            new["vol_weight"] = round(max(0.1, new["vol_weight"] - strength * 0.03), 3)
        return new