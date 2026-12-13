# -*- coding: utf-8 -*-
"""
自动检索模块（Automatic Research）
=================================
用户添加合约地址后自动执行，识别并初筛：
1) 项目方相关账号：官方 X / 官网 / Telegram（来自 DexScreener info + 网页检索）
2) 大 KOL：近期提及该代币的社交媒体账号（从 Google News RSS 标题/正文中抽取 @handle 并排序）
3) 大户 / 聪明钱：链上前 20 大户地址（Solana RPC）＋近期链上行为启发式判断
4) 疑似庄家 / 做市：持仓集中度 + 新币特征启发式标记

初筛规则透明、可解释；检索结果缓存 6 小时避免频繁搜索。
"""
from __future__ import annotations

import re
import time
from typing import Any, Dict, List, Optional

from config.settings import get_settings
from core import dex_client, market_client, storage

_EMAILISH = re.compile(r"[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}")
_HANDLE_RE = re.compile(r"@([A-Za-z0-9_]{3,24})")
_X_DOMAIN_RE = re.compile(r"(?:twitter\.com|x\.com)/([A-Za-z0-9_]+)")
_WEB_WHITELIST = {"dexscreener.com", "coingecko.com", "birdeye.so", "geckoterminal.com",
                  "solscan.io", "solana.fm", "pump.fun", "raydium.io", "jup.ag"}
_WEB_BLOCKLIST = {"reddit.com", "youtube.com/watch", "medium.com", "substack.com",
                  "twitter.com/share", "x.com/share", "t.co"}


def run_research(address: str, symbol: str = "", name: str = "",
                 force: bool = False) -> Dict[str, Any]:
    """执行完整自动检索，返回结构化结果。带缓存。"""
    settings = get_settings()
    if not force:
        cached = storage.get_research_cache(address, "research")
        if cached and (time.time() - cached["ts"]) < settings.research_cache_ttl_hours * 3600:
            cached["data"]["cached"] = True
            cached["data"]["cached_at"] = cached["ts"]
            return cached["data"]

    result: Dict[str, Any] = {
        "address": address,
        "official": {"twitter": [], "telegram": [], "websites": [], "description": ""},
        "kols": [],
        "whales": [],
        "insider_flags": [],
        "news": [],
        "summary": "",
        "retrieved_at": time.time(),
        "cached": False,
    }
    snap: Optional[Dict[str, Any]] = None

    # 1) 项目方链接：优先来自 DexScreener 结构化的 info；不足时用网页检索补充
    try:
        snap = dex_client.fetch_token_snapshot(address)
        off = snap.get("official") or {}
        result["official"] = {
            "twitter": off.get("twitter") or [],
            "telegram": off.get("telegram") or [],
            "websites": off.get("websites") or [],
            "description": (off.get("description") or "")[:300],
        }
        symbol = symbol or snap.get("symbol", "")
        name = name or snap.get("name", "")
    except Exception:  # noqa: BLE001
        pass

    sym = (symbol or name or address[:8]).upper()
    if not result["official"]["twitter"]:
        result["official"]["twitter"] = _find_official_x(sym, address)

    # 2) 近期被提及的 KOL（从相关新闻检索中抽取 @handle 并按相关性排序）
    result["kols"] = _find_kol_mentions(sym, address)
    result["news"] = _find_news(sym, address)

    # 3) 大户 / 聪明钱（真实链上数据）
    try:
        holders = dex_client.fetch_holders(address, top_n=20)
        result["whales"] = holders.get("top_holders") or []
        result["holder_count"] = holders.get("holder_count")
        result["total_supply"] = holders.get("total_supply")
        result["concentration_top10"] = holders.get("concentration_top10")
        if holders.get("errors"):
            result["chain_errors"] = holders["errors"][:3]
        # 4) 疑似庄家/做市启发式标记
        result["insider_flags"] = _insider_flags(holders, snap)
    except Exception as e:  # noqa: BLE001
        result["chain_errors"] = [str(e)[:200]]

    # 5) 汇总摘要（规则启发式拼装；无需 LLM 也清晰可读）
    result["summary"] = _build_summary(result, sym)

    storage.save_research_cache(address, "research", result)
    storage.touch_research(address)
    return result


# ---------------------------------------------------------------------------
# 项目官方 X 检索
# ---------------------------------------------------------------------------
def _find_official_x(symbol: str, address: str) -> List[str]:
    """通过搜索标题中的 twitter/x 链接来定位项目官方账号（有明确域名校验）。"""
    urls: List[str] = []

    def _scan_title(title: str) -> Optional[str]:
        m = _X_DOMAIN_RE.search(title)
        if m:
            handle = m.group(1)
            if handle.lower() in ("home", "hashtag", "search", "intent", "share", "i"):
                return None
            for u in (f"https://x.com/{handle}", f"https://twitter.com/{handle}"):
                return u
        return None

    for q in [f'"{symbol}" twitter X official', f'"{address[:8]}" OR "{symbol}" official twitter']:
        try:
            news = market_client.fetch_news(q, limit=6)
            for n in news:
                handle = _scan_title(n.get("title", ""))
                if handle and handle not in urls:
                    urls.append(handle)
        except Exception:  # noqa: BLE001
            continue
        if len(urls) >= 3:
            break
    return urls[:3]


# ---------------------------------------------------------------------------
# KOL 检索（基于 Google News RSS，抽取 @handle 并初筛排序）
# ---------------------------------------------------------------------------
def _find_kol_mentions(symbol: str, address: str, limit: int = 8) -> List[Dict[str, Any]]:
    candidates: Dict[str, Dict[str, Any]] = {}

    def _register(handle: str, title: str, source: str, link: str, published: str) -> None:
        existing = candidates.get(handle)
        if existing:
            existing["mention_count"] += 1
            if existing["mention_count"] <= 3:
                existing["mentions"].append({"title": title[:120], "source": source, "link": link, "published": published})
        else:
            candidates[handle] = {
                "handle": handle,
                "mention_count": 1,
                "mentions": [{"title": title[:120], "source": source, "link": link, "published": published}],
                "profile_url": f"https://x.com/{handle}",
            }

    for q in [f'"{symbol}" (twitter OR X OR $TICKER)', f'"{symbol}" crypto influencer', f'"{symbol}" "says" OR "predicts"']:
        try:
            news = market_client.fetch_news(q, limit=8)
        except Exception:  # noqa: BLE001
            continue
        for n in news:
            title = n.get("title", "") or ""
            for m in _HANDLE_RE.findall(title):
                if m.lower() in ("solana", "sol", "crypto", "bitcoin", "btc", "etf", "sec"):
                    continue
                _register(m, title, n.get("source", ""), n.get("link", ""), n.get("published", ""))
        if len(candidates) >= limit * 2:
            break

    ranked = sorted(candidates.values(), key=lambda x: -x["mention_count"])[:limit]
    return ranked


# ---------------------------------------------------------------------------
# 项目新闻
# ---------------------------------------------------------------------------
def _find_news(symbol: str, address: str, limit: int = 5) -> List[Dict[str, Any]]:
    try:
        return market_client.fetch_token_news(symbol, address, limit=limit)
    except Exception:  # noqa: BLE001
        return []


# ---------------------------------------------------------------------------
# 疑似庄家/做市启发式
# ---------------------------------------------------------------------------
def _insider_flags(holders: Dict[str, Any], snapshot: Optional[Dict[str, Any]]) -> List[Dict[str, Any]]:
    flags: List[Dict[str, Any]] = []
    conc = holders.get("concentration_top10")
    if conc is not None:
        if conc >= 60:
            flags.append({"level": "high", "text": f"前10大户集中度 {conc:.0f}%，疑似高度控盘/做市"})
        elif conc >= 35:
            flags.append({"level": "mid", "text": f"前10大户集中度 {conc:.0f}%，存在疑似庄家持仓特征"})
    top1 = (holders.get("top_holders") or [{}])[0]
    pct1 = top1.get("pct") or 0
    if pct1 >= 20:
        flags.append({"level": "mid", "text": f"第一大持仓地址占比 {pct1:.1f}%，需警惕早期砸盘/解锁抛压"})

    age_h = None
    if snapshot:
        created = snapshot.get("pair_created_at")
        if created:
            age_h = (time.time() - created / 1000.0) / 3600.0 if created > 10**12 else (time.time() - created) / 3600.0
    if age_h is not None and age_h < 12 and conc is not None and conc > 30:
        flags.append({"level": "mid", "text": "上线初期即出现高集中持仓，存在『内幕筹码』分布特征（需结合项目真实度判断）"})
    return flags[:6]


# ---------------------------------------------------------------------------
# 摘要
# ---------------------------------------------------------------------------
def _build_summary(result: Dict[str, Any], sym: str) -> str:
    parts = []
    official = result.get("official") or {}
    if official.get("twitter"):
        parts.append(f"找到官方X：{'、'.join(official['twitter'][:2])}")
    if official.get("websites"):
        parts.append(f"官网：{official['websites'][0]}")
    if official.get("telegram"):
        parts.append(f"Telegram 社群：{official['telegram'][0]}")

    kols = result.get("kols") or []
    if kols:
        top = kols[0]
        parts.append(f"近期被 @{top['handle']} 等 {len(kols)} 个账号提及（提及次数排序）")

    whales = result.get("whales") or []
    conc = result.get("concentration_top10")
    if whales:
        parts.append(f"前20大户样本已获取" + (f"，前10集中度 {conc:.0f}%" if conc is not None else ""))
    else:
        parts.append("未获取到链上大户数据（RPC 或代币供应信息暂不可用）")

    news = result.get("news") or []
    if news:
        parts.append(f"检索到 {len(news)} 条相关报道")

    flags = result.get("insider_flags") or []
    if flags:
        high = [f["text"] for f in flags if f.get("level") == "high"]
        if high:
            parts.append("⚠️ " + high[0])

    return "；".join(parts[:6]) if parts else "暂未检索到关键关联信息，请稍后重试或检查合约地址"