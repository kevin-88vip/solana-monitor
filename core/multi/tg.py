# -*- coding: utf-8 -*-
"""Telegram 真实推送（HTTP Bot API）"""
from __future__ import annotations

import httpx

from .config import settings


def tg_notify(address: str, symbol: str, decision: dict) -> bool:
    token = settings.TELEGRAM_BOT_TOKEN
    chat_id = settings.TELEGRAM_CHAT_ID
    if not token or not chat_id:
        return False
    text = (
        "🚨 <b>SOL 监控 · 决策推送</b>\n"
        f"合约: <code>{address[:12]}...</code>\n"
        f"符号: {symbol or '-'}\n"
        f"决策: <b>{decision.get('decision', '观望')}</b>\n"
        f"信心: {decision.get('confidence', 0)}\n"
        f"优先级: {decision.get('priority', '中')}\n"
        f"现价: ${decision.get('price') or 0:,.6f}\n"
        f"止盈: ${decision.get('take_profit') or 0:,.6f}\n"
        f"止损: ${decision.get('stop_loss') or 0:,.6f}\n"
        f"原因: {decision.get('reason', '')}"
    )
    try:
        r = httpx.post(
            f"https://api.telegram.org/bot{token}/sendMessage",
            json={"chat_id": chat_id, "text": text, "parse_mode": "HTML"},
            timeout=8.0,
        )
        r.raise_for_status()
        return True
    except Exception:  # noqa: BLE001
        return False