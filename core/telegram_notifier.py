# -*- coding: utf-8 -*-
"""
Telegram 推送模块
=================
- 通过 Bot API 发送消息（requests，无额外依赖）
- 推送场景：新买入建议 / 卖出·止盈建议 / 止损建议 / 大盘异常(BTC±5%) / 重大政策 / 量能异动 / 对称结构
- 全部可开关：TELEGRAM_ENABLED + PUSH_* 环境变量（界面也可切换）
- 冷却去重：同一币种同一场景在 cooldown 内不重复推送（默认 15 分钟）
- 测试：python scripts/test_telegram.py（会真实发送一条测试消息）
"""
from __future__ import annotations

import time
from typing import Any, Dict, Optional

import requests

from config.settings import Settings, get_settings
from core import storage

_API = "https://api.telegram.org/bot{token}/sendMessage"


# ---------------------------------------------------------------------------
# 消息构建
# ---------------------------------------------------------------------------
def fmt_num(v: Any, digits: int = 6) -> str:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return "—"
    if f == 0:
        return "0"
    if f >= 1_000_000:
        return f"${f/1_000_000:.2f}M"
    if f >= 10_000:
        return f"${f/1_000:.2f}K"
    if f >= 1:
        return f"${f:,.4f}"
    return f"${f:.{digits}f}"


def _symbol(snapshot: Dict[str, Any]) -> str:
    return snapshot.get("symbol") or (snapshot.get("address") or "")[:6]


def build_token_advice_message(advice: Dict[str, Any], snapshot: Dict[str, Any]) -> Dict[str, str]:
    """构造 AI 建议推送消息（买入/卖出/止损统一入口）。"""
    symbol = _symbol(snapshot)
    action_map = {
        "buy": "🟢 新买入建议",
        "sell": "🔴 卖出/止盈建议",
        "stop": "⛔ 止损建议",
        "watch": "👁 观察建议",
    }
    action_label = action_map.get(advice.get("action", ""), "📋 建议")
    lines = [
        f"<b>{action_label} · {symbol}</b>",
        f"当前价：{fmt_num(snapshot.get('price_usd'))}",
        f"建议入场：{fmt_num(advice.get('entry'))}",
        f"止盈目标：{fmt_num(advice.get('take_profit'))}",
        f"止损点位：{fmt_num(advice.get('stop_loss'))}",
        f"优先级：{'⭐' * int(advice.get('priority') or 3)} (1-5，数值越小越优先)",
        f"信心度：{float(advice.get('confidence') or 0)*100:.0f}%",
        "",
        f"理由：{advice.get('reason', '')[:200]}",
    ]
    if advice.get("strategy"):
        lines.append(f"策略：{advice['strategy'][:200]}")
    lines.append(f"<a href='https://dexscreener.com/solana/{snapshot.get('address', '')}'>DexScreener</a>")
    return {
        "title": f"{action_label} {symbol}",
        "content": "\n".join(lines),
    }


def build_market_message(btc_info: Dict[str, Any]) -> Dict[str, str]:
    dev = float(btc_info.get("deviation_pct") or 0)
    direction = "⚠️ 异常上涨" if dev >= 0 else "⚠️ 异常下跌"
    lines = [
        f"<b>📊 大盘异常：{direction}</b>",
        f"BTC 当前：${float(btc_info.get('price') or 0):,.0f}",
        f"相对基线偏离：{dev:+.2f}%（阈值 ±{float(btc_info.get('threshold_pct') or 5):.0f}%）",
        f"24h 涨跌：{float(btc_info.get('change_24h') or 0):+.2f}%",
        "",
        "建议：检查仓位与止损纪律，避免大盘剧烈波动下的追涨杀跌。",
    ]
    return {"title": f"大盘异常 {direction}", "content": "\n".join(lines)}


def build_policy_message(news_item: Dict[str, Any]) -> Dict[str, str]:
    lines = [
        "📰 <b>重大政策/宏观消息</b>",
        f"标题：{news_item.get('title', '')[:150]}",
        f"来源：{news_item.get('source', '')}",
        f"时间：{news_item.get('published', '')}",
        f"链接：{news_item.get('link', '')}",
    ]
    return {"title": "重大政策消息", "content": "\n".join(lines)}


def build_volume_message(metrics: Dict[str, Any], snapshot: Dict[str, Any]) -> Dict[str, str]:
    symbol = _symbol(snapshot)
    tf_vol = metrics.get("volume_tf") or {}
    lines = [f"🔥 <b>量能异常放大 · {symbol}</b>", ""]
    for tf in ["5m", "15m", "30m", "1h", "4h"]:
        v = tf_vol.get(tf) or {}
        ratio = v.get("volume_ratio") or 0
        if ratio >= 1.8:
            lines.append(f"{tf}: 量比 {ratio:.1f}x（当前 {fmt_num(v.get('window_volume'), 0)}）")
    lines.append(f"价格：{fmt_num(snapshot.get('price_usd'))}")
    return {"title": f"量能异动 {symbol}", "content": "\n".join(lines)}


def build_symmetry_message(metrics: Dict[str, Any], snapshot: Dict[str, Any]) -> Dict[str, str]:
    symbol = _symbol(snapshot)
    st = metrics.get("structure") or {}
    lines = [
        f"📐 <b>对称结构形成 · {symbol}</b>",
        f"形态：{st.get('pattern', 'none')}",
        f"描述：{st.get('description', '')}",
        f"支撑：{fmt_num(st.get('support_price'))}",
        f"阻力：{fmt_num(st.get('resistance_price'))}",
        f"对称度：{float(st.get('symmetry_score') or 0):.2f}",
    ]
    return {"title": f"对称结构 {symbol}", "content": "\n".join(lines)}


# ---------------------------------------------------------------------------
# 发送与编排
# ---------------------------------------------------------------------------
def send_message(text: str, settings: Optional[Settings] = None) -> bool:
    """真实发送消息到 Telegram；失败抛异常。"""
    s = settings or get_settings()
    url = _API.format(token=s.telegram_bot_token)
    resp = requests.post(
        url,
        data={"chat_id": s.telegram_chat_id, "text": text, "parse_mode": "HTML",
              "disable_web_page_preview": True},
        timeout=15,
    )
    data = resp.json()
    if not data.get("ok"):
        raise RuntimeError(f"Telegram API 错误: {data.get('description')}")
    return True


def _enabled(kind: str, s: Settings) -> bool:
    if not s.telegram_enabled:
        return False
    return s.push_enabled.get(kind, True)


def _cooldown_ok(kind: str, address: str, s: Settings) -> bool:
    last = storage.latest_alert_ts(kind, address)
    return (time.time() - last) > s.alert_cooldown_minutes * 60


def push_alert(kind: str, title: str, content: str, address: str = "",
               settings: Optional[Settings] = None) -> bool:
    """
    统一推送入口：检查开关 → 冷却去重 → 发送 → 记录。
    返回是否成功发送。
    """
    s = settings or get_settings()
    if not _enabled(kind, s):
        storage.save_alert(kind, title, content, address, sent=0)
        return False
    if not _cooldown_ok(kind, address, s):
        return False

    try:
        send_message(content, s)
        storage.save_alert(kind, title, content, address, sent=1)
        return True
    except Exception as e:  # noqa: BLE001
        storage.save_alert(kind, title, content, address, sent=0)
        # 推送失败不阻塞主流程，仅记录
        print(f"[telegram] 推送失败 kind={kind}: {e}")
        return False


def push_token_advice(advice: Dict[str, Any], snapshot: Dict[str, Any],
                      settings: Optional[Settings] = None) -> bool:
    """按建议类型推送（buy/sell/stop 命中开关场景）。"""
    action = advice.get("action", "")
    kind_map = {"buy": "buy", "sell": "sell", "stop": "stop", "watch": "watch"}
    kind = kind_map.get(action, "watch")
    msg = build_token_advice_message(advice, snapshot)
    return push_alert(kind, msg["title"], msg["content"], snapshot.get("address", ""), settings)


def push_all_events(metrics_map: Dict[str, Dict[str, Any]],
                    snapshots: Dict[str, Dict[str, Any]],
                    advice_map: Dict[str, Dict[str, Any]],
                    btc_info: Optional[Dict[str, Any]] = None,
                    policy_news: Optional[list] = None,
                    settings: Optional[Settings] = None) -> Dict[str, bool]:
    """
    在每次刷新周期中执行全部推送规则：
    - 每个币：买入/止损建议、量能异动、对称结构
    - 全局：大盘异常、政策消息
    返回 {event_key: sent}
    """
    s = settings or get_settings()
    sent: Dict[str, bool] = {}

    for addr, snapshot in snapshots.items():
        metrics = metrics_map.get(addr)
        if not metrics:
            continue
        advice = advice_map.get(addr) or {}
        action = advice.get("action", "")

        if action in ("buy", "sell", "stop"):
            if push_token_advice(advice, snapshot, s):
                sent[f"advice_{action}_{addr[:8]}"] = True

        # 量能异动
        tf_vol = metrics.get("volume_tf") or {}
        max_ratio = max([(tf_vol.get(tf) or {}).get("volume_ratio") or 0 for tf in tf_vol] or [0])
        if max_ratio >= 2.0:
            msg = build_volume_message(metrics, snapshot)
            if push_alert("volume", msg["title"], msg["content"], addr, s):
                sent[f"volume_{addr[:8]}"] = True

        # 对称结构
        pattern = (metrics.get("structure") or {}).get("pattern")
        if pattern == "symmetrical_triangle":
            msg = build_symmetry_message(metrics, snapshot)
            if push_alert("symmetry", msg["title"], msg["content"], addr, s):
                sent[f"symmetry_{addr[:8]}"] = True

    # 大盘异常
    if btc_info and btc_info.get("abnormal"):
        msg = build_market_message(btc_info)
        if push_alert("market", msg["title"], msg["content"], settings=s):
            sent["market_abnormal"] = True

    # 政策消息（取第一条未推送过的）
    if policy_news:
        for item in policy_news[:1]:
            msg = build_policy_message(item)
            if push_alert("policy", msg["title"], msg["content"], settings=s):
                sent["policy_news"] = True
                break

    return sent