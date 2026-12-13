# -*- coding: utf-8 -*-
"""
Telegram 推送自测脚本
=====================
真实发送一条测试消息到配置的 Chat ID，验证 Token / 网络 / 目标是否可用。

用法：
    cp .env.example .env        # 首次使用
    python scripts/test_telegram.py
    # 期望输出：✅ 推送成功！请检查你的 Telegram 是否收到「🧪 Solana 监控测试消息」

也支持临时指定：
    TELEGRAM_BOT_TOKEN=xxx TELEGRAM_CHAT_ID=yyy python scripts/test_telegram.py
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from config.settings import get_settings
from core.telegram_notifier import send_message


def main() -> int:
    s = get_settings()
    print(f"Bot Token : {s.telegram_bot_token[:12]}...")
    print(f"Chat ID   : {s.telegram_chat_id}")

    if not s.telegram_bot_token or ":" not in s.telegram_bot_token:
        print("❌ TELEGRAM_BOT_TOKEN 无效（格式应为 123456:ABC...）")
        return 1
    if not s.telegram_chat_id:
        print("❌ TELEGRAM_CHAT_ID 为空")
        return 1

    text = (
        "🧪 Solana 监控测试消息\n"
        "如果你看到这条消息，说明 Telegram 推送配置成功 ✅\n"
        f"时间：{__import__('time').strftime('%Y-%m-%d %H:%M:%S')}\n"
        "接下来平台会自动推送：新买入建议 / 卖出止盈 / 止损 / 大盘异常 / 政策消息 / 量能异动 / 对称结构"
    )
    try:
        send_message(text, s)
        print("✅ 推送成功！请检查你的 Telegram 是否收到测试消息。")
        return 0
    except Exception as e:  # noqa: BLE001
        print(f"❌ 推送失败：{e}")
        print("\n排查建议：")
        print("1. Token 是否与 BotFather 创建的一致（格式 123456:ABC...）")
        print("2. Chat ID 是否是你与 Bot 对话的 chat_id（可用 @userinfobot 查询）")
        print("3. 服务器能否访问 api.telegram.org（部分网络需要代理）")
        print("4. 尝试在浏览器打开：https://api.telegram.org/bot<TOKEN>/getMe 验证 Token")
        return 2


if __name__ == "__main__":
    raise SystemExit(main())