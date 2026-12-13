# -*- coding: utf-8 -*-
"""LLM 研判（可选）：环境提供大模型凭据时启用；否则返回 None，由规则评分兜底。"""
from __future__ import annotations

import json
from typing import Any, Dict, Optional

from .config import settings


def llm_available() -> bool:
    return bool(settings.LLM_BASE_URL) and bool(settings.LLM_API_KEY)


def llm_judge(prompt_context: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """调用 LLM 输出决策 JSON；任何失败返回 None（不阻塞主链路）。"""
    if not llm_available():
        return None
    try:
        from langchain_openai import ChatOpenAI
        llm = ChatOpenAI(
            model=settings.LLM_MODEL,
            api_key=settings.LLM_API_KEY,
            base_url=settings.LLM_BASE_URL,
            temperature=0.2,
            timeout=settings.LLM_TIMEOUT,
        )
        text = llm.invoke(
            "你是 Solana 一级市场风控决策大脑。基于以下三方报告给出 JSON 决策：\n"
            + json.dumps(prompt_context, ensure_ascii=False)[:6000]
            + '\n输出严格 JSON：{"decision":"买入/止盈/止损/观望","confidence":0-100,'
              '"reason":"一句话","take_profit":price,"stop_loss":price}'
        ).content
        start, end = text.find("{"), text.rfind("}")
        if start >= 0 and end > start:
            return json.loads(text[start:end + 1])
    except Exception:  # noqa: BLE001
        pass
    return None