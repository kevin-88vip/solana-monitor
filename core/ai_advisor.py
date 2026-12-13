# -*- coding: utf-8 -*-
"""
AI 综合研判模块
===============
- 优先调用 OpenAI 兼容的 /chat/completions（可通过 .env 配置任意兼容端点，如
  OpenAI / DeepSeek / OpenRouter / 火山方舟 / Ollama 等）
- 未配置 LLM_API_KEY 时自动降级为规则引擎建议（analysis.rule_advice），
  保证平台开箱即用、永不 Mock。
- 输出与规则引擎同构的建议卡，前端可统一渲染。
"""
from __future__ import annotations

import json
import re
import time
from typing import Any, Dict, Optional

import requests

from config.settings import get_settings
from core.analysis import rule_advice

SYSTEM_PROMPT = """你是专业的 Solana 一级市场（新币/Meme）短线交易分析师，专注新上线的低市值代币。
你的判断必须：
1. 严格基于给出的数据，禁止编造任何数据；
2. 充分考虑风险：流动性、持仓集中度、控盘嫌疑、上线时长、量能异动、结构形态；
3. 给出清晰可执行的点位与优先级；
4. 输出【严格 JSON】，不要输出任何额外文字或 Markdown 代码块标记。
输出 JSON 结构：
{
  "action": "buy | watch | sell | stop",
  "entry": 0.0,
  "take_profit": 0.0,
  "stop_loss": 0.0,
  "priority": 1,
  "confidence": 0.85,
  "reason": "简要理由（200字内，含关键风险提示）",
  "strategy": "完整策略描述"
}
说明：
- action=buy  表示可介入；watch 表示观察；sell 表示减仓/止盈；stop 表示规避/止损
- priority 1-5，1 最高优先级
- confidence 0-1
- 新币/控盘/流动性风险过高时，confidence 不得超过 0.6
"""


def _extract_json(text: str) -> Dict[str, Any]:
    """稳健地从句式文本中提取 JSON 对象。"""
    if not text:
        raise ValueError("empty LLM output")
    text = text.strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text)
        text = re.sub(r"\s*```$", "", text).strip()
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        pass
    # 提取第一个 { ... } 块
    m = re.search(r"\{.*\}", text, re.DOTALL)
    if m:
        try:
            return json.loads(m.group(0))
        except json.JSONDecodeError:
            pass
    raise ValueError("cannot parse JSON from LLM output")


def _normalize_advice(raw: Dict[str, Any], metrics: Dict[str, Any]) -> Dict[str, Any]:
    """标准化 LLM 输出字段；缺失时用规则引擎兜底。"""
    action = str(raw.get("action", "watch")).lower()
    if action not in ("buy", "watch", "sell", "stop"):
        action = "watch"
    try:
        entry = float(raw.get("entry") or 0)
    except (TypeError, ValueError):
        entry = float(metrics.get("price") or 0)
    def _num(key: str, fallback: float = 0.0) -> float:
        try:
            v = raw.get(key)
            return float(v) if v is not None else fallback
        except (TypeError, ValueError):
            return fallback
    tp = _num("take_profit", entry * 1.15)
    sl = _num("stop_loss", entry * 0.92 if entry else 0)
    try:
        priority = int(raw.get("priority") or 3)
        priority = min(5, max(1, priority))
    except (TypeError, ValueError):
        priority = 3
    try:
        confidence = float(raw.get("confidence") or 0.5)
        confidence = min(1.0, max(0.0, confidence))
    except (TypeError, ValueError):
        confidence = 0.5
    reason = str(raw.get("reason") or "模型未给出理由，请结合规则引擎基线参考")[:300]
    strategy = str(raw.get("strategy") or "")[:500]
    return {
        "source": "llm",
        "action": action,
        "entry": entry,
        "take_profit": tp,
        "stop_loss": sl,
        "priority": priority,
        "confidence": round(confidence, 2),
        "reason": reason,
        "strategy": strategy,
        "score": (metrics.get("score") or {}).get("total"),
    }


def ai_advice(metrics: Dict[str, Any], snapshot: Dict[str, Any]) -> Dict[str, Any]:
    """
    生成 AI 建议卡。若未配置 LLM，降级为规则引擎。
    """
    settings = get_settings()
    # 规则引擎基线（永远可用）
    rule = rule_advice(metrics, snapshot)

    if not settings.llm_api_key:
        rule["backend"] = "rule_engine（未配置 LLM_API_KEY，如需 AI 解读请配置 .env）"
        return rule

    payload = _build_prompt_payload(metrics, snapshot)
    try:
        text = _call_llm(payload, settings)
        raw = _extract_json(text)
        advice = _normalize_advice(raw, metrics)
        # 模型未返回 reason 时注入规则引擎理由
        if not advice.get("reason"):
            advice["reason"] = rule["reason"]
        if not advice.get("strategy"):
            advice["strategy"] = rule["strategy"]
        return advice
    except Exception as e:  # noqa: BLE001
        rule["backend"] = f"rule_engine（LLM 调用失败自动降级: {e}）"
        rule["llm_error"] = str(e)
        return rule


def _build_prompt_payload(metrics: Dict[str, Any], snapshot: Dict[str, Any]) -> Dict[str, Any]:
    """把指标结构化为 LLM 可读的上下文。"""
    comp = (metrics.get("score") or {}).get("components") or {}
    tf_vol = metrics.get("volume_tf") or {}
    holders = metrics.get("holders") or {}
    risks = [r["text"] for r in (metrics.get("risks") or [])]
    top_holders = [f"#{h['rank']} {h['address'][:10]}... {h['pct']:.1f}%" for h in (holders.get("top_holders") or [])[:5]]
    return {
        "token": {
            "symbol": snapshot.get("symbol", ""),
            "name": snapshot.get("name", ""),
            "address": snapshot.get("address", ""),
            "age_hours": metrics.get("age_hours"),
        },
        "market": {
            "price_usd": metrics.get("price"),
            "market_cap": metrics.get("market_cap"),
            "liquidity_usd": metrics.get("liquidity_usd"),
            "volume_24h_usd": metrics.get("volume_h24"),
            "price_change_pct": metrics.get("price_change"),
        },
        "volume_tf": tf_vol,
        "structure": {
            "pattern": (metrics.get("structure") or {}).get("pattern"),
            "description": (metrics.get("structure") or {}).get("description"),
            "support": (metrics.get("structure") or {}).get("support_price"),
            "resistance": (metrics.get("structure") or {}).get("resistance_price"),
            "trend": (metrics.get("structure") or {}).get("trend"),
        },
        "holders": {
            "total_supply": holders.get("total_supply"),
            "holder_count": holders.get("holder_count"),
            "concentration_top10": holders.get("concentration_top10"),
            "top_holders_sample": top_holders,
        },
        "risks": risks,
        "score_components": comp,
        "score_total": (metrics.get("score") or {}).get("total"),
    }


def _call_llm(payload: Dict[str, Any], settings) -> str:
    base = settings.llm_base_url.rstrip("/")
    url = base + "/chat/completions" if not base.endswith("/chat/completions") else base
    body = {
        "model": settings.llm_model,
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": f"请对以下代币进行综合研判并输出 JSON：\n{json.dumps(payload, ensure_ascii=False, default=str)}"},
        ],
        "temperature": 0.2,
        "max_completion_tokens": 1200,
        "stream": False,
    }
    headers = {
        "Content-Type": "application/json",
        "Authorization": f"Bearer {settings.llm_api_key}",
    }
    resp = requests.post(url, json=body, headers=headers, timeout=settings.llm_timeout)
    resp.raise_for_status()
    # 部分 OpenAI 兼容端点（如火山方舟等）即使 stream=false 也返回 SSE，
    # 这里统一兼容两种响应格式。
    try:
        data = resp.json()
        if isinstance(data, dict) and data.get("choices"):
            return (data["choices"][0]["message"]["content"] or "").strip()
    except ValueError:
        pass
    # 兜底：解析 SSE 流 data: {...} 分块，拼接 delta.content
    chunks = [
        line[5:].strip()
        for line in resp.text.splitlines()
        if line.startswith("data:") and line[5:].strip() not in ("", "[DONE]")
    ]
    texts: list = []
    for c in chunks:
        try:
            obj = json.loads(c)
            for ch in obj.get("choices", []):
                delta = ch.get("delta", {}) or {}
                if delta.get("content"):
                    texts.append(delta["content"])
        except (json.JSONDecodeError, TypeError):
            continue
    if texts:
        return "".join(texts).strip()
    raise ValueError(f"LLM 响应无法解析: {resp.text[:200]}")


def batch_ai_advice(metrics_map: Dict[str, Dict[str, Any]],
                    snapshots: Dict[str, Dict[str, Any]]) -> Dict[str, Dict[str, Any]]:
    """批量生成（逐币调用，失败自动降级，不影响其他币）。"""
    out: Dict[str, Dict[str, Any]] = {}
    for addr, metrics in metrics_map.items():
        out[addr] = ai_advice(metrics, snapshots.get(addr) or {})
    return out