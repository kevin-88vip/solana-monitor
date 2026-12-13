# -*- coding: utf-8 -*-
"""数据源包装层：将真实响应整理为 Agent 可直接消费的结构。

顶层函数：
- get_token_snapshot(address): DexScreener 精炼快照（价格/流动性/量/价格变化/池龄）
- get_largest_holders(address): RPC 前 N 大持仓（集中度）
- get_birdeye_security(address): Birdeye 安全 flag（未配 Key 返回 None）
- fetch_ohlcv(pool, timeframe): GeckoTerminal 真实 K 线
"""
from __future__ import annotations

import time
from typing import Any, Dict, List, Optional

import httpx

from .clients import birdeye, dex, rpc
from .config import settings

_TIMEOUT = 5.0
_RETRY = 1


class DataSourceError(Exception):
    pass


def get_token_snapshot(address: str) -> Optional[Dict[str, Any]]:
    """DexScreener 精炼快照；失败/无数据返回 None（不伪造）"""
    try:
        res = dex.fetch_token(address)
        if not res.get("ok"):
            return None
        p = res["pair"]
        liquidity = (p.get("liquidity") or {}).get("usd", 0) or 0
        price = float((p.get("priceUsd") or "0") or 0)
        return {
            "address": address,
            "symbol": (p.get("baseToken") or {}).get("symbol", ""),
            "name": (p.get("baseToken") or {}).get("name", ""),
            "pool_address": p.get("address", ""),
            "dex": p.get("dexId", ""),
            "price_usd": price,
            "liquidity_usd": liquidity,
            "fdv": float(p.get("fdv") or 0) or None,
            "volume_24h_usd": float((p.get("volume") or {}).get("h24", 0) or 0),
            "volume_6h_usd": float((p.get("volume") or {}).get("h6", 0) or 0),
            "volume_1h_usd": float((p.get("volume") or {}).get("h1", 0) or 0),
            "price_change": {k: float(v) for k, v in (p.get("priceChange") or {}).items()},
            "pair_created_at_ms": p.get("pairCreatedAt"),
            "now_ms": time.time() * 1000,
            "url": p.get("url", ""),
            "mint_authority": None,  # 由 RPC 单独补齐
            "freeze_authority": None,
        }
    except Exception:  # noqa: BLE001
        return None


def enrich_with_rpc(snapshot: Dict[str, Any]) -> Dict[str, Any]:
    """用 RPC 补齐 mint 权限（真实链上数据）"""
    if not snapshot:
        return snapshot
    try:
        mint = rpc.fetch_mint(snapshot["address"])
        if mint.get("ok"):
            snapshot["mint_authority"] = mint.get("mint_authority")
            snapshot["freeze_authority"] = mint.get("freeze_authority")
            snapshot["supply"] = mint.get("supply")
            snapshot["decimals"] = mint.get("decimals")
    except Exception:  # noqa: BLE001
        snapshot["mint_authority"] = None
        snapshot["freeze_authority"] = None
    return snapshot


def get_largest_holders(address: str, limit: int = 10) -> Dict[str, Any]:
    """RPC 前 N 大持仓占比（真实）：top_concentration_pct / top_n / supply 参考"""
    try:
        res = rpc.fetch_largest_accounts(address, limit=limit)
        if not res.get("ok"):
            return {"top_concentration_pct": -1.0, "top_n": 0, "accounts": [], "note": res.get("error")}
        accounts = res["accounts"]
        total = sum(a.get("ui_amount") or 0 for a in accounts)
        mint = rpc.fetch_mint(address)
        supply = float((mint.get("supply") or 0)) / (10 ** int(mint.get("decimals") or 0)) if mint.get("ok") else None
        if supply and supply > 0:
            top_pct = round(total / supply * 100, 2)
        else:
            top_pct = round(total / (total or 1) * 100, 2)
        return {"top_concentration_pct": top_pct, "top_n": len(accounts), "accounts": accounts,
                "supply": supply, "note": "RPC真实数据"}
    except Exception as e:  # noqa: BLE001
        return {"top_concentration_pct": -1.0, "top_n": 0, "accounts": [], "note": str(e)}


def get_birdeye_security(address: str) -> Optional[Dict[str, Any]]:
    """Birdeye 安全 flag；未配 Key 或失败返回 None"""
    res = birdeye.fetch_security(address)
    if not res.get("ok"):
        return None
    data = (res.get("data") or {}).get("result") or {}
    if not isinstance(data, dict):
        data = res.get("data") or {}
    return {
        "honeypot": bool(data.get("honeypot")),
        "buy_tax": data.get("buy_tax"),
        "sell_tax": data.get("sell_tax"),
        "is_blacklisted": bool(data.get("is_blacklisted")),
        "holder_count": data.get("holder_count"),
        "liquidity_locked": data.get("liquidity_lock"),
        "creator_hold_percent": data.get("creator_holder_percentage"),
    }


class GeckoTerminalClient:
    """GeckoTerminal 公开 API（免费无 key）：真实 K 线 OHLC"""

    def __init__(self) -> None:
        self._base = settings.GECKOTERMINAL_API

    def fetch_ohlcv(self, pool_address: str, timeframe: str = "minute", aggregate: int = 15, limit: int = 160) -> List[Dict[str, Any]]:
        url = f"{self._base}/networks/solana/pools/{pool_address}/ohlcv?timeframe={timeframe}&aggregate={aggregate}&limit={limit}"
        last_err: Optional[Exception] = None
        for _ in range(_RETRY):
            try:
                r = httpx.get(url, timeout=_TIMEOUT, headers={"Accept": "application/json"})
                r.raise_for_status()
                data = r.json()
                raw = (data.get("data") or {}).get("attributes", {}).get("ohlcv_list") or []
                out = []
                for row in raw:
                    if len(row) >= 6:
                        out.append({"ts": row[0] * 1000, "open": row[1], "high": row[2],
                                    "low": row[3], "close": row[4], "volume": row[5]})
                return out
            except Exception as e:  # noqa: BLE001
                last_err = DataSourceError(f"GeckoTerminal error: {e}")
            time.sleep(0.2)
        raise last_err or DataSourceError("GeckoTerminal unavailable")


gecko = GeckoTerminalClient()


def fetch_ohlcv(pool_address: str, timeframe: str = "minute", aggregate: int = 15, limit: int = 160) -> List[Dict[str, Any]]:
    try:
        return gecko.fetch_ohlcv(pool_address, timeframe=timeframe, aggregate=aggregate, limit=limit)
    except DataSourceError:
        return []


def fetch_recent_activity(address: str, limit: int = 30) -> Dict[str, Any]:
    """RPC 最近交易活动（真实）：签名数量 + 尝试解析最新几笔的转账金额"""
    try:
        sigs = rpc._call("getSignaturesForAddress", [address, {"limit": limit}])
        items = sigs or []
        amounts = []
        for s in items[:8]:
            try:
                tx = rpc._call("getTransaction", [s.get("signature"), {"encoding": "json", "maxSupportedTransactionVersion": 0}])
                meta = tx.get("meta") or {}
                pre = (meta.get("preBalances") or [])[0] if (meta.get("preBalances") or []) else 0
                post = (meta.get("postBalances") or [])[0] if (meta.get("postBalances") or []) else 0
                amounts.append(abs(post - pre) / 1e9)
            except Exception:  # noqa: BLE001
                continue
        return {"signature_count": len(items), "recent_transfers_lamports": [round(a, 4) for a in amounts],
                "note": "RPC真实交易签名"}
    except Exception as e:  # noqa: BLE001
        return {"signature_count": 0, "recent_transfers_lamports": [], "note": str(e)}