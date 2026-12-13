# -*- coding: utf-8 -*-
"""
技术指标与结构识别
==================
- EMA（5/9/12/21/50/99）
- 各周期（5m/15m/30m/1h/4h）成交量与量比（当前周期 vs 前 N 周期均值）
- 对称性结构识别：对称三角/旗形、支撑/阻力、布林带收窄
- 为 K 线图生成叠加标注（趋势线、EMA、结构标签）
"""
from __future__ import annotations

import math
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
import pandas as pd

# ---------------------------------------------------------------------------
# EMA
# ---------------------------------------------------------------------------
def ema(series: pd.Series, period: int) -> pd.Series:
    return series.ewm(span=period, adjust=False).mean()


# ---------------------------------------------------------------------------
# 量能
# ---------------------------------------------------------------------------
def volume_windows(df: pd.DataFrame, base_tf_minutes: int = 5, lookback_n: int = 12) -> Dict[str, Any]:
    """
    计算当前周期成交量与量比。
    - window_volume  : 最近一根 K 线成交量（若含「当前未收盘」k线，则同一窗口）
    - avg_volume     : 前 lookback_n 根 K 线平均成交量
    - volume_ratio   : window_volume / avg_volume（>2 视为异动量能）
    输入 df 需含 close / volume，按时间升序。
    """
    if df is None or df.empty or len(df) < 2:
        return {"window_volume": 0.0, "avg_volume": 0.0, "volume_ratio": 0.0, "n_candles": 0}

    vol = df["volume"].astype(float)
    window_vol = float(vol.iloc[-1]) if len(vol) > 0 else 0.0
    # 参考窗口：最近一根之前的 lookback_n 根（避免用「当前未完成k线」当基线）
    base = vol.iloc[-(1 + lookback_n):-1] if len(vol) > lookback_n + 1 else vol.iloc[:-1]
    avg_vol = float(base.mean()) if len(base) else 0.0
    ratio = (window_vol / avg_vol) if avg_vol > 0 else 0.0
    return {
        "window_volume": window_vol,
        "avg_volume": avg_vol,
        "volume_ratio": round(ratio, 2),
        "n_candles": len(df),
    }


def multi_tf_volume(ohlcv_map: Dict[str, pd.DataFrame]) -> Dict[str, Dict[str, Any]]:
    """对 5m/15m/30m/1h/4h 分别计算量能指标（各周期用其自身 K 线）。"""
    out: Dict[str, Dict[str, Any]] = {}
    for tf in ["5m", "15m", "30m", "1h", "4h"]:
        df = ohlcv_map.get(tf)
        if df is not None and not df.empty:
            out[tf] = volume_windows(df, lookback_n=12)
        else:
            out[tf] = {"window_volume": 0.0, "avg_volume": 0.0, "volume_ratio": 0.0, "n_candles": 0}
        out[tf]["timeframe"] = tf
    return out


# ---------------------------------------------------------------------------
# 对称性结构识别
# ---------------------------------------------------------------------------
def _pivot_points(df: pd.DataFrame, left: int = 2, right: int = 2) -> Tuple[List[Dict], List[Dict]]:
    """Fractal 枢轴点（局部高点/低点）。"""
    highs, lows = [], []
    n = len(df)
    if n < left + right + 1:
        return highs, lows
    h = df["high"].values
    l = df["low"].values
    ts = df["timestamp"].values
    for i in range(left, n - right):
        win_h = h[i - left:i + right + 1]
        win_l = l[i - left:i + right + 1]
        if h[i] == win_h.max() and (h[i] > win_h.mean()):
            highs.append({"ts": int(ts[i]), "price": float(h[i]), "idx": i})
        if l[i] == win_l.min() and (l[i] < win_l.mean()):
            lows.append({"ts": int(ts[i]), "price": float(l[i]), "idx": i})
    return highs, lows


def _fit_line(points: List[Dict]) -> Tuple[float, float, float]:
    """最小二乘拟合 y = slope*x + intercept，返回 (slope, intercept, r2)。"""
    if len(points) < 2:
        return 0.0, 0.0, 0.0
    xs = np.array([p["ts"] for p in points], dtype=float)
    ys = np.array([p["price"] for p in points], dtype=float)
    if len(set(xs)) < 2:
        return 0.0, 0.0, 0.0
    slope, intercept = np.polyfit(xs, ys, 1)
    yhat = slope * xs + intercept
    ss_res = float(np.sum((ys - yhat) ** 2))
    ss_tot = float(np.sum((ys - ys.mean()) ** 2))
    r2 = 1.0 - ss_res / ss_tot if ss_tot > 0 else 0.0
    return float(slope), float(intercept), r2


def detect_symmetry(df: pd.DataFrame) -> Dict[str, Any]:
    """
    识别对称性结构：
    1) 对称三角：近 N 个枢轴高点拟合上轨（下降），枢轴低点拟合下轨（上升），
       斜率绝对值相近（对称度 = 1 - |k_up + k_down| / (|k_up|+|k_down|+eps)），且通道收敛。
    2) 旗形/通道：上下轨近似平行（同向斜率）。
    3) 布林带收窄（突破前蓄势）。
    返回结构信息与用于绘图的坐标。
    """
    result: Dict[str, Any] = {
        "pattern": "none",
        "symmetry_score": 0.0,
        "contracting": False,
        "support_price": None,
        "resistance_price": None,
        "trendlines": [],   # [{"type":"support"/"resistance","points":[[ts,price],...]}]
        "description": "",
    }
    if df is None or df.empty or len(df) < 15:
        return result

    highs, lows = _pivot_points(df)
    # 取最近最多 6 个枢轴点拟合
    up_pts = highs[-6:]
    dn_pts = lows[-6:]

    if len(up_pts) >= 2 and len(dn_pts) >= 2:
        k_up, b_up, r2_up = _fit_line(up_pts)
        k_dn, b_dn, r2_dn = _fit_line(dn_pts)
        denom = abs(k_up) + abs(k_dn) + 1e-9
        sym = 1.0 - abs(k_up + k_dn) / denom

        # 通道收敛程度：当前带宽 vs 起始带宽
        last_ts = float(df["timestamp"].iloc[-1])
        first_ts = float(df["timestamp"].iloc[0])
        band_start = (k_up - k_dn) * first_ts + (b_up - b_dn)
        band_end = (k_up - k_dn) * last_ts + (b_up - b_dn)
        contracting = abs(band_end) < abs(band_start) * 0.95 and abs(band_start) > 0

        if k_dn > k_up:
            # 上升支撑 + 下降阻力 = 对称/收敛三角
            if sym >= 0.6 and contracting:
                result["pattern"] = "symmetrical_triangle"
                result["description"] = "对称三角收敛形态：多空力量趋于平衡，关注突破方向"
            elif k_up < 0 and k_dn > 0:
                result["pattern"] = "triangle"
                result["description"] = "楔形/三角收敛，等待方向选择"
            else:
                result["pattern"] = "channel"
                result["description"] = "平行通道结构"
        else:
            result["pattern"] = "channel"
            result["description"] = "平行通道结构"

        result["symmetry_score"] = round(sym, 2)
        result["contracting"] = bool(contracting)

        # 当前支撑/阻力（外推到最后K线时间）
        t = last_ts
        result["resistance_price"] = round(k_up * t + b_up, 12)
        result["support_price"] = round(k_dn * t + b_dn, 12)
        result["trendlines"] = [
            {"type": "resistance", "points": [[int(p["ts"]), round(p["price"], 12)] for p in up_pts]},
            {"type": "support", "points": [[int(p["ts"]), round(p["price"], 12)] for p in dn_pts]},
        ]
    else:
        # 数据不足以拟合枢轴，退化为：近期高低点 + 布林带收窄
        close = df["close"].astype(float)
        last_close = float(close.iloc[-1])
        result["resistance_price"] = round(float(df["high"].tail(20).max()), 12)
        result["support_price"] = round(float(df["low"].tail(20).min()), 12)
        mid = close.rolling(20).mean().iloc[-1]
        std = close.rolling(20).std().iloc[-1]
        if pd.notna(mid) and pd.notna(std) and std > 0:
            bandwidth = (4 * std) / mid
            if bandwidth < 0.08:  # 带宽 <8% 视为收窄
                result["pattern"] = "squeeze"
                result["contracting"] = True
                result["description"] = "波动率收窄（布林带挤压），突破临近"
        if result["pattern"] == "none":
            result["pattern"] = "range"
            result["description"] = "价格处于区间震荡"

    # 均线趋势辅助描述
    if df is not None and len(df) > 21:
        close = df["close"].astype(float)
        e9 = ema(close, 9).iloc[-1]
        e21 = ema(close, 21).iloc[-1]
        e50 = ema(close, 50).iloc[-1] if len(close) >= 50 else None
        result["ema_state"] = "金叉（多头）" if e9 > e21 else "死叉（空头）"
        if e50 is not None:
            if e9 > e21 > e50:
                result["trend"] = "多头排列"
            elif e9 < e21 < e50:
                result["trend"] = "空头排列"
            else:
                result["trend"] = "震荡"
        else:
            result["trend"] = result["ema_state"]
    return result


# ---------------------------------------------------------------------------
# 组合指标：一张 K 线图所需的全部叠加层
# ---------------------------------------------------------------------------
def add_indicators(df: pd.DataFrame, periods=(5, 9, 12, 21, 50)) -> pd.DataFrame:
    if df is None or df.empty:
        return df
    out = df.copy()
    for p in periods:
        if len(out) >= p:
            out[f"ema{p}"] = ema(out["close"], p)
    return out