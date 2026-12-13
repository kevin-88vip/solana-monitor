# -*- coding: utf-8 -*-
"""
核心单元测试（无需外网 / 无需 LLM Key）
=======================================
覆盖：存储、行情解析、指标、结构识别、规则建议、消息构造。
运行：python -m pytest tests/test_core.py -v
"""
from __future__ import annotations

import json
import math
import sys
import time
from pathlib import Path

import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from config.settings import Settings
from core import analysis, indicators, storage
from core.telegram_notifier import (build_market_message, build_policy_message,
                                    build_token_advice_message, fmt_num)


# ---------------------------------------------------------------------------
# 存储（数据库路径由 conftest.py 的 DB_PATH 指向 /tmp 测试库）
# ---------------------------------------------------------------------------
def test_storage_token_crud():
    storage.add_token("Addr111111111111111111111111111111111111111", symbol="TEST", name="Test Coin")
    storage.add_token("Addr222222222222222222222222222222222222222", symbol="T2")
    tokens = storage.list_tokens()
    assert len(tokens) == 2
    t = storage.get_token("Addr111111111111111111111111111111111111111")
    assert t["symbol"] == "TEST"
    storage.remove_token("Addr222222222222222222222222222222222222222")
    assert len(storage.list_tokens()) == 1  # 软删除：默认列表不再展示
    assert len(storage.list_tokens(include_inactive=True)) == 2  # 记录仍保留（不丢失）


def test_storage_snapshot():
    storage.add_token("Addr111111111111111111111111111111111111111")
    storage.save_snapshot("Addr111111111111111111111111111111111111111", {"price_usd": 1.23})
    snap = storage.latest_snapshot("Addr111111111111111111111111111111111111111")
    assert snap["price_usd"] == 1.23
    assert len(storage.snapshot_history("Addr111111111111111111111111111111111111111")) == 1


def test_storage_btc_and_alerts():
    storage.save_btc_state({"baseline_price": 60000, "baseline_ts": 0, "last_price": 61000,
                            "last_ts": 0, "last_alert_kind": "", "last_alert_ts": 0})
    state = storage.get_btc_state()
    assert state["baseline_price"] == 60000
    storage.save_alert("market", "异常", "内容", sent=1)
    assert len(storage.list_alerts()) == 1
    assert storage.latest_alert_ts("market") > 0


# ---------------------------------------------------------------------------
# 行情解析（真实数据结构样例）
# ---------------------------------------------------------------------------
DEXSAMPLE = {
    "chainId": "solana", "dexId": "raydium", "pairAddress": "PairAddr",
    "baseToken": {"address": "DezXAZ8z7PnrnRJjz3wXBoRgixCa6xgiBpCbyd1GfVCQ",
                  "name": "Bonk", "symbol": "BONK"},
    "quoteToken": {"symbol": "WSOL"},
    "priceUsd": "0.0000234", "priceNative": "0.000000042",
    "txns": {"m5": {"buys": 100, "sells": 50}},
    "volume": {"h24": 5000000, "h6": 1300000, "h1": 300000, "m5": 10000},
    "priceChange": {"m5": 1.5, "h1": 2.3, "h6": 5.6, "h24": 12.3},
    "liquidity": {"usd": 250000, "base": 1000, "quote": 100},
    "fdv": 30000000, "marketCap": 25000000, "pairCreatedAt": 1720000000000,
    "url": "https://dexscreener.com/solana/PairAddr",
    "info": {
        "websites": [{"label": "Official Website", "url": "https://bonkcoin.com"}],
        "socials": [{"type": "twitter", "url": "https://twitter.com/bonk_inu"},
                     {"type": "telegram", "url": "https://t.me/BonkCoinAnn"}],
        "description": "Decentralized community driven meme token",
    },
}


def test_fetch_token_snapshot_parsing(monkeypatch):
    """用真实结构样例验证 DexScreener 解析逻辑（不访问网络）。"""
    from core import dex_client

    calls = {}

    def fake_best_pair(address):
        calls["best"] = address
        return DEXSAMPLE

    def fake_gt_info(address):
        return {"name": "Bonk", "symbol": "BONK"}

    def fake_jup(address):
        return 0.0000234

    monkeypatch.setattr(dex_client, "best_pair", fake_best_pair)
    monkeypatch.setattr(dex_client, "geckoterminal_token_info", fake_gt_info)
    monkeypatch.setattr(dex_client, "jupiter_price", fake_jup)

    snap = dex_client.fetch_token_snapshot("DezXAZ8z7PnrnRJjz3wXBoRgixCa6xgiBpCbyd1GfVCQ")
    assert snap["ok"] is True
    assert snap["symbol"] == "BONK"
    assert snap["price_usd"] == pytest.approx(0.0000234)
    assert snap["liquidity_usd"] == pytest.approx(250000)
    assert snap["official"]["twitter"] == ["https://twitter.com/bonk_inu"]
    assert snap["official"]["websites"] == ["https://bonkcoin.com"]


def test_ohlcv_resample_30m():
    from core import dex_client
    # 构造 4 根 15m K 线 -> 重采样为 2 根 30m（base_ts 对齐到 30min 桶边界）
    base_ts = 1720000000 // 1800 * 1800 + 1800
    df = pd.DataFrame([
        {"timestamp": base_ts, "open": 1, "high": 1.2, "low": 0.9, "close": 1.1, "volume": 100},
        {"timestamp": base_ts + 900, "open": 1.1, "high": 1.4, "low": 1.0, "close": 1.3, "volume": 200},
        {"timestamp": base_ts + 1800, "open": 1.3, "high": 1.5, "low": 1.2, "close": 1.4, "volume": 150},
        {"timestamp": base_ts + 2700, "open": 1.4, "high": 1.6, "low": 1.3, "close": 1.5, "volume": 250},
    ])
    out = dex_client._resample_ohlcv(df, "30min")
    assert len(out) == 2
    assert out.iloc[0]["open"] == 1.0
    assert out.iloc[0]["high"] == 1.4
    assert out.iloc[0]["low"] == 0.9
    assert out.iloc[0]["close"] == 1.3
    assert out.iloc[0]["volume"] == 300


# ---------------------------------------------------------------------------
# 指标
# ---------------------------------------------------------------------------
def _mk_df(n=100, seed=1):
    import numpy as np
    rng = np.random.default_rng(seed)
    base = rng.normal(0.0001, 0.00002, n).cumsum() + 0.001
    close = np.maximum(base, 1e-8)
    high = close * (1 + np.abs(rng.normal(0, 0.02, n)))
    low = close * (1 - np.abs(rng.normal(0, 0.02, n)))
    vol = np.abs(rng.normal(1000, 300, n))
    vol[-1] = vol.mean() * 5  # 最后一根异动量能
    ts = [1720000000 + i * 300 for i in range(n)]
    return pd.DataFrame({"timestamp": ts, "open": close, "high": high, "low": low,
                         "close": close, "volume": vol})


def test_ema_length():
    s = pd.Series(range(1, 101), dtype=float)
    assert len(indicators.ema(s, 9)) == 100
    assert indicators.ema(s, 9).iloc[-1] > 95


def test_volume_ratio_detects_anomaly():
    df = _mk_df()
    r = indicators.volume_windows(df, lookback_n=12)
    assert r["volume_ratio"] > 2.5


def test_multi_tf_volume():
    df = _mk_df()
    out = indicators.multi_tf_volume({"5m": df, "15m": df})
    assert "5m" in out and "15m" in out
    assert "timeframe" in out["5m"]


def test_detect_symmetry_triangle():
    # 构造收敛区间内的摆动序列：上轨（阻力）下行、下轨（支撑）上行，
    # 价格在两者之间做类三角收敛运动 -> 应识别为对称三角
    n = 100
    import numpy as np
    rng = np.random.default_rng(7)
    ts = [1720000000 + i * 900 for i in range(n)]
    upper = np.linspace(1.0, 0.9, n)   # 下降阻力
    lower = np.linspace(0.8, 0.9, n)   # 上升支撑（与之收敛）
    pos = np.linspace(0, np.pi * 12, n)
    mid = (upper + lower) / 2
    half = (upper - lower) / 2
    price = mid + half * np.sin(pos) + rng.normal(0, 0.004, n)
    price = np.clip(price, lower, upper)
    high = price + np.abs(rng.normal(0, 0.004, n))
    low = price - np.abs(rng.normal(0, 0.004, n))
    high = np.maximum(high, low + 0.001)
    df = pd.DataFrame({"timestamp": ts, "open": price, "high": high, "low": low,
                       "close": price, "volume": rng.uniform(800, 1200, n)})
    res = indicators.detect_symmetry(df)
    assert res["pattern"] in ("symmetrical_triangle", "triangle")
    assert res["symmetry_score"] > 0.3


# ---------------------------------------------------------------------------
# 分析 / 规则建议
# ---------------------------------------------------------------------------
def _synthetic_metrics():
    snap = {
        "price_usd": 0.001, "market_cap": 2_000_000, "liquidity_usd": 300_000,
        "volume_h24": 1_000_000, "price_change_m5": 2.0, "price_change_h1": 5.0,
        "price_change_h6": 15.0, "price_change_h24": 40.0, "pair_created_at": 1720000000000,
        "official": {"twitter": ["https://x.com/x"]},
    }
    ohlcv = {"5m": _mk_df(), "15m": _mk_df(seed=2), "30m": _mk_df(seed=3),
             "1h": _mk_df(seed=4), "4h": _mk_df(seed=5)}
    holders = {"ok": True, "concentration_top10": 40.0,
               "top_holders": [{"rank": 1, "address": "A", "amount": 100, "pct": 20.0}]}
    research = {"summary": "x", "insider_flags": []}
    return analysis.build_metrics(snap, ohlcv, holders, research), snap


def test_build_metrics_and_rule_advice():
    metrics, snap = _synthetic_metrics()
    assert "score" in metrics and "risks" in metrics
    assert 0 <= metrics["score"]["total"] <= 100
    advice = analysis.rule_advice(metrics, snap)
    assert advice["action"] in ("buy", "watch", "sell", "stop")
    assert advice["confidence"] > 0
    assert advice["entry"] > 0


def test_high_risk_caps_score():
    snap = {"price_usd": 0.001, "market_cap": 100000, "liquidity_usd": 5000,
            "volume_h24": 10000, "price_change_h1": -10.0, "pair_created_at": None,
            "official": {}}
    metrics = analysis.build_metrics(snap, {}, {"concentration_top10": 90.0,
                                                "top_holders": [{"rank": 1, "pct": 95.0}]}, {})
    assert metrics["score"]["total"] <= 62 and metrics["score"]["high_risk"] is True


# ---------------------------------------------------------------------------
# Telegram 消息构造
# ---------------------------------------------------------------------------
def test_tg_message_builders():
    advice = {"action": "buy", "entry": 0.001, "take_profit": 0.0013,
              "stop_loss": 0.0009, "priority": 1, "confidence": 0.8,
              "reason": "放量突破对称三角", "strategy": "突破追入"}
    snap = {"symbol": "TEST", "address": "Addr111111111111111111111111111111111111111",
            "price_usd": 0.001}
    m = build_token_advice_message(advice, snap)
    assert "TEST" in m["title"] and "买入" in m["title"]

    btc = {"price": 70000, "deviation_pct": -5.5, "threshold_pct": 5.0, "change_24h": -3.0}
    m2 = build_market_message(btc)
    assert "异常下跌" in m2["title"]

    m3 = build_policy_message({"title": "SEC sues XYZ", "source": "Coindesk", "link": "http://x"})
    assert "政策" in m3["title"]

    assert fmt_num(1500000, 0) == "$1.50M"
    assert fmt_num(0.0000234, 8) == "$0.00002340"


def test_settings_defaults(monkeypatch):
    # 测试环境默认会关闭 Telegram（见 conftest），此处单独模拟“未设置环境变量”的场景
    monkeypatch.delenv("TELEGRAM_ENABLED", raising=False)
    s = Settings()
    assert s.telegram_bot_token == "9256274366:AAEit6VWiHAVMSnpb_HLBSzP1G6690McHHg"
    assert s.telegram_chat_id == "2058313485"
    assert s.telegram_enabled is True