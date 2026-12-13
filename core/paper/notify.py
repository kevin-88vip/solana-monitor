"""Telegram 通知（轻量封装，凭据缺失/发送失败不阻断交易主流程）。"""
from __future__ import annotations

import os
import time

import httpx

_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN") or os.getenv("TG_BOT_TOKEN")
_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID") or os.getenv("TG_CHAT_ID")


def send(text: str, disable_notification: bool = False) -> bool:
    if not _BOT_TOKEN or not _CHAT_ID:
        return False
    try:
        resp = httpx.post(
            f"https://api.telegram.org/bot{_BOT_TOKEN}/sendMessage",
            json={
                "chat_id": _CHAT_ID,
                "text": text,
                "parse_mode": "HTML",
                "disable_notification": disable_notification,
            },
            timeout=10,
        )
        return resp.status_code == 200
    except Exception:
        return False


def send_markdown(text: str, disable_notification: bool = False) -> bool:
    if not _BOT_TOKEN or not _CHAT_ID:
        return False
    try:
        resp = httpx.post(
            f"https://api.telegram.org/bot{_BOT_TOKEN}/sendMessage",
            json={
                "chat_id": _CHAT_ID,
                "text": text,
                "parse_mode": "Markdown",
                "disable_notification": disable_notification,
            },
            timeout=10,
        )
        return resp.status_code == 200
    except Exception:
        return False