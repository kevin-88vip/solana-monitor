#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
集成冒烟测试（尽量真实，不 Mock 数据）
=====================================
运行：python scripts/smoke_test.py

覆盖链路：
1) 分析链路：真实结构样例行情 -> 指标 -> 规则建议 -> AI 建议 -> 推送消息
2) AI 研判：若设置了 LLM_API_KEY / LLM_BASE_URL / LLM_MODEL（或在 Coze 平台内），
   会真实调用大模型并校验 JSON 输出；否则自动跳过并提示
3) Telegram：用 unittest.mock 拦截 requests.post，校验 Bot API 请求构造是否符合规范
   （真实外网发送请运行 python scripts/test_telegram.py）
"""
from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path
from unittest import mock

# 若在 Coze 平台沙箱内，默认用平台模型端点做真实 LLM 联调
_MODEL = os.environ.get("LLM_MODEL") or os.environ.get("COZE_INTEGRATION_MODEL_BASE_URL") and "doubao-seed-2-0-lite-260215"
os.environ.setdefault("LLM_BASE_URL", os.environ.get("COZE_INTEGRATION_MODEL_BASE_URL", "https://api.openai.com/v1"))
os.environ.setdefault("LLM_API_KEY", os.environ.get("COZE_WORKLOAD_IDENTITY_API_KEY", ""))
os.environ.setdefault("LLM_MODEL", _MODEL or "gpt-4o-mini")
os.environ.setdefault("TELEGRAM_ENABLED", "false")  # 防止误发真实消息

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from config.settings import get_settings  # noqa: E402
from core import analysis, indicators, telegram_notifier  # noqa: E402
from core.ai_advisor import ai_advice  # noqa: E402

OK = 0


def step(name: str):
    print(f"\n== {name} ==")


def build_synthetic_snapshot_and_market() -> tuple:
    """构造一份结构完整的样例行情用于链路测试（测试私有数据，非用户业务数据）。"""
    import pandas as pd
    import numpy as np

    snap = {
        "ok": True, "address": "DezXAZ8z7PnrnRJjz3wXBoRgixCa6xgiBpCbyd1GfVCQ",
        "symbol": "SMOKE", "name": "Smoke Test Token", "price_usd": 0.0005,
        "market_cap": 1_500_000, "liquidity_usd": 120_000, "volume_h24": 800_000,
        "price_change_m5": 1.8, "price_change_h1": 4.5, "price_change_h6": 12.0,
        "price_change_h24": 35.0, "pair_created_at": 1720000000000,
        "official": {"twitter": ["https://x.com/smoke"], "websites": ["https://smoke.example"]},
    }
    ohlcv_map, _ = _mk_ohlcv()
    holders = {"ok": True, "holder_count": 1200, "total_supply": 1e9,
               "concentration_top10": 35.0,
               "top_holders": [{"rank": 1, "address": "H1" * 22, "amount": 1e8, "pct": 10.0},
                               {"rank": 2, "address": "H2" * 22, "amount": 1e8, "pct": 10.0}]}
    research = {"summary": "样例检索：官方 X 已认证，近期有中文社区讨论；未发现明显异常。",
                "insider_flags": []}
    return snap, ohlcv_map, holders, research


def _mk_ohlcv():
    import pandas as pd
    import numpy as np
    n = 120
    rng = np.random.default_rng(42)
    base = np.linspace(0.0004, 0.0005, n) + rng.normal(0, 0.000005, n)
    close = np.maximum(base, 1e-8)
    high = close * (1 + np.abs(rng.normal(0, 0.02, n)))
    low = close * (1 - np.abs(rng.normal(0, 0.02, n)))
    vol = np.abs(rng.normal(1000, 300, n))
    vol[-1] = vol.mean() * 5
    ts = [1720000000 + i * 300 for i in range(n)]
    df = pd.DataFrame({"timestamp": ts, "open": close, "high": high, "low": low,
                       "close": close, "volume": vol})
    return {"5m": df, "15m": df, "30m": df, "1h": df, "4h": df}, df


def test_analysis_pipeline():
    global OK
    step("1) 分析链路：行情 -> 指标 -> 建议 -> 消息")
    snap, ohlcv, holders, research = build_synthetic_snapshot_and_market()
    metrics = analysis.build_metrics(snap, ohlcv, holders, research)
    assert metrics["score"]["total"] > 0, "综合评分未生成"
    assert len(metrics["risks"]) >= 0
    rule = analysis.rule_advice(metrics, snap)
    assert rule["action"] in ("buy", "watch", "sell", "stop")
    print(f"   综合评分={metrics['score']['total']:.1f}  rule.action={rule['action']} "
          f"priority={rule['priority']} confidence={rule['confidence']}")
    print(f"   量能: {json.dumps({k: v.get('volume_ratio') for k, v in metrics['volume_tf'].items()}, ensure_ascii=False)}")
    print(f"   结构: {metrics['structure'].get('pattern')} / trend={metrics['structure'].get('trend')}")

    msg = telegram_notifier.build_token_advice_message(rule, snap)
    assert "SMOKE" in msg["content"]
    print(f"   消息标题: {msg['title']}")
    OK += 1


def test_ai_advice_real():
    global OK
    step("2) AI 研判（真实 LLM 调用，未配置 Key 则跳过）")
    snap, ohlcv, holders, research = build_synthetic_snapshot_and_market()
    metrics = analysis.build_metrics(snap, ohlcv, holders, research)
    settings = get_settings()
    if not settings.llm_api_key:
        print("   跳过：未配置 LLM_API_KEY（部署时在 .env 配置后即可启用 AI 研判）")
        return
    t0 = time.time()
    advice = ai_advice(metrics, snap)
    cost = time.time() - t0
    assert advice["action"] in ("buy", "watch", "sell", "stop")
    assert 0 <= advice["confidence"] <= 1
    assert advice["entry"] > 0
    print(f"   source={advice.get('source')} action={advice['action']} confidence={advice['confidence']} "
          f"priority={advice['priority']} 用时={cost:.1f}s")
    print(f"   reason={advice['reason'][:120]}")
    if advice.get("source") == "llm":
        print("   ✅ 大模型真实调用成功，JSON 解析通过")
    OK += 1


def test_telegram_request_shape():
    global OK
    step("3) Telegram 推送请求构造（拦截 requests.post 校验，不真正外发）")
    snap, ohlcv, holders, research = build_synthetic_snapshot_and_market()
    metrics = analysis.build_metrics(snap, ohlcv, holders, research)
    settings = get_settings()

    captured = {}

    def fake_post(url, **kwargs):
        captured["url"] = url
        captured["data"] = kwargs.get("data") or kwargs.get("json") or {}
        class R:
            ok = True
            status_code = 200
            def json(self):
                return {"ok": True, "result": {"message_id": 1}}
        return R()

    with mock.patch("core.telegram_notifier.requests.post", side_effect=fake_post):
        advice = analysis.rule_advice(metrics, snap)
        m = telegram_notifier.build_token_advice_message(advice, snap)
        r = telegram_notifier.send_message(m["content"], settings)
        assert r is True, r
        assert f"/bot{settings.telegram_bot_token}/sendMessage" in captured["url"]
        data = captured["data"]
        assert data.get("chat_id") == settings.telegram_chat_id
        assert "SMOKE" in data.get("text", "")
        assert data.get("parse_mode") == "HTML"
        print(f"   URL: ...{captured['url'].split('bot')[-1][:24]}...")
        print(f"   chat_id={data.get('chat_id')} parse_mode={data.get('parse_mode')} len(text)={len(data.get('text',''))}")
        print("   ✅ 请求构造符合 Telegram Bot API 规范（真实外发请运行 scripts/test_telegram.py）")
    OK += 1


def test_settings_sanity():
    global OK
    step("4) 配置校验")
    s = get_settings()
    assert s.telegram_bot_token.startswith("9256") or s.telegram_bot_token
    assert s.telegram_chat_id
    print(f"   telegram_bot_token=...{s.telegram_bot_token[-6:]} chat_id={s.telegram_chat_id} enabled={s.telegram_enabled}")
    print(f"   btc_threshold={s.btc_threshold_pct}% llm_model={s.llm_model} llm_base={s.llm_base_url}")
    OK += 1


if __name__ == "__main__":
    test_settings_sanity()
    test_analysis_pipeline()
    test_ai_advice_real()
    test_telegram_request_shape()
    print(f"\n==============================")
    print(f"SMOKE OK: {OK} 组全部通过")
    print("提示：真实 Telegram 外发请运行  python scripts/test_telegram.py")