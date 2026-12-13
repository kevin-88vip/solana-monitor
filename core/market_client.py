# -*- coding: utf-8 -*-
"""
大盘监控与新闻检索
=================
- BTC 价格（CoinGecko 免费接口，Binance 兜底）
- BTC 异常检测：以「基线价格」为锚，涨跌超过阈值（默认 5%）触发大盘异常
- 政策/宏观新闻：Google News RSS（免费、无需 Key），关键词过滤出重大政策类消息
"""
from __future__ import annotations

import re
import time
import xml.etree.ElementTree as ET
from typing import Any, Dict, List, Optional

import requests

from config.settings import get_settings
from core.cache import ttl_cache

_TIMEOUT = 8


@ttl_cache(ttl=60)
def fetch_btc_snapshot() -> Dict[str, Any]:
    """返回 BTC 实时快照：价格、24h 涨跌幅、市值。失败时抛 DataSourceError。"""
    # 首选 CoinGecko
    try:
        url = "https://api.coingecko.com/api/v3/simple/price"
        params = {"ids": "bitcoin", "vs_currencies": "usd",
                  "include_24hr_change": "true", "include_market_cap": "true"}
        resp = requests.get(url, params=params, timeout=_TIMEOUT,
                            headers={"User-Agent": "Mozilla/5.0"})
        resp.raise_for_status()
        d = (resp.json().get("bitcoin") or {})
        price = float(d.get("usd") or 0)
        if not price:
            raise ValueError("empty price")
        return {
            "price": price,
            "change_24h": float(d.get("usd_24h_change") or 0),
            "market_cap": float(d.get("usd_market_cap") or 0),
            "source": "coingecko",
        }
    except Exception:  # noqa: BLE001
        pass

    # 兜底：Binance 公共行情
    try:
        url = "https://api.binance.com/api/v3/ticker/24hr"
        resp = requests.get(url, params={"symbol": "BTCUSDT"}, timeout=_TIMEOUT)
        resp.raise_for_status()
        d = resp.json()
        return {
            "price": float(d.get("lastPrice") or 0),
            "change_24h": float(d.get("priceChangePercent") or 0),
            "market_cap": None,
            "source": "binance",
        }
    except Exception:  # noqa: BLE001
        pass

    raise RuntimeError("BTC 价格获取失败（CoinGecko / Binance 均不可用）")


def evaluate_btc_market(snapshot: Dict[str, Any]) -> Dict[str, Any]:
    """
    基于历史基线的 BTC 大盘评估。
    首次运行自动设置基线；此后对比「当前价 vs 基线价」是否偏离阈值（默认 5%）。
    返回：
    {
      price, change_24h, baseline_price, deviation_pct, direction,
      abnormal: bool, status: "abnormal_up"|"abnormal_down"|"normal"
    }
    """
    from core import storage

    state = storage.get_btc_state()
    price = snapshot.get("price") or 0
    threshold = get_settings().btc_threshold_pct

    baseline = state.get("baseline_price")
    if not baseline:
        baseline = price
        storage.save_btc_state({
            "baseline_price": baseline,
            "baseline_ts": time.time(),
            "last_price": price,
            "last_ts": time.time(),
            "last_alert_kind": "",
            "last_alert_ts": 0,
        })
    else:
        storage.save_btc_state({
            **state,
            "last_price": price,
            "last_ts": time.time(),
        })

    deviation_pct = ((price - baseline) / baseline * 100.0) if baseline else 0.0
    abnormal = abs(deviation_pct) >= threshold
    direction = "up" if deviation_pct >= 0 else "down"
    status = f"abnormal_{direction}" if abnormal else "normal"

    return {
        "price": price,
        "change_24h": snapshot.get("change_24h"),
        "baseline_price": baseline,
        "deviation_pct": deviation_pct,
        "threshold_pct": threshold,
        "abnormal": abnormal,
        "direction": direction,
        "status": status,
    }


# ---------------------------------------------------------------------------
# 新闻检索（Google News RSS）
# ---------------------------------------------------------------------------
def fetch_news(query: str, limit: int = 15) -> List[Dict[str, Any]]:
    """
    Google News RSS 搜索。无 Key、免费。
    返回 [{title, source, published, link, snippet}]，按时间倒序。
    """
    url = "https://news.google.com/rss/search"
    params = {"q": query, "hl": "en-US", "gl": "US", "ceid": "US:en"}
    resp = requests.get(url, params=params, timeout=_TIMEOUT,
                        headers={"User-Agent": "Mozilla/5.0"})
    resp.raise_for_status()
    root = ET.fromstring(resp.content)
    items = []
    for item in root.iter("item"):
        title = _node_text(item, "title")
        link = _node_text(item, "link")
        pub = _node_text(item, "pubDate")
        source = ""
        src_el = item.find("source")
        if src_el is not None:
            source = src_el.text or ""
        desc = _strip_html(_node_text(item, "description"))
        items.append({
            "title": title,
            "link": link,
            "source": source,
            "published": pub,
            "snippet": desc,
        })
        if len(items) >= limit:
            break
    return items


def _node_text(item: ET.Element, tag: str) -> str:
    el = item.find(tag)
    return (el.text or "").strip() if el is not None and el.text else ""


def _strip_html(s: str) -> str:
    return re.sub(r"<[^>]+>", "", s or "").strip()


def is_policy_news(item: Dict[str, Any], keywords: Optional[List[str]] = None) -> bool:
    """判断新闻是否属于『政策/监管/宏观』重大消息。"""
    kws = keywords or get_settings().policy_keywords
    text = f"{item.get('title', '')} {item.get('snippet', '')}".lower()
    return any(kw in text for kw in kws)


@ttl_cache(ttl=300)
def fetch_policy_news(limit: int = 8) -> List[Dict[str, Any]]:
    """拉取并过滤出政策/宏观类新闻。"""
    settings = get_settings()
    try:
        news = fetch_news(settings.news_query, limit=25)
    except Exception:  # noqa: BLE001
        return []
    policy = [n for n in news if is_policy_news(n)]
    return policy[:limit]


def fetch_token_news(symbol: str, address: str, limit: int = 6) -> List[Dict[str, Any]]:
    """检索某代币近期被报道/提及的新闻。"""
    symbol = (symbol or address[:6]).strip().upper()
    addr_frag = address[:8]
    queries = [
        f'"{symbol}" Solana crypto token',
        f'"{addr_frag}" OR "{symbol}" meme coin news',
    ]
    seen = set()
    out = []
    for q in queries:
        try:
            news = fetch_news(q, limit=8)
            for n in news:
                key = n.get("title", "")
                if key in seen:
                    continue
                seen.add(key)
                out.append(n)
        except Exception:  # noqa: BLE001
            continue
        if len(out) >= limit:
            break
    return out[:limit]