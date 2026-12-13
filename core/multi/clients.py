# -*- coding: utf-8 -*-
"""真实数据源客户端：DexScreener（公开免费） / Solana RPC / Birdeye（可选增强）

约束：所有结果均来自真实 HTTP 请求；任何数据源不可用时明确返回错误状态，
绝不伪造成功数据。
"""
from __future__ import annotations

import time
from typing import Any, Dict, List, Optional

import httpx

from .config import settings

_TIMEOUT = 5.0
_RETRY = 1


class DataSourceError(Exception):
    pass


class DexScreenerClient:
    """DexScreener 公开 API：token 行情/流动性/成交量/价格变化"""

    def __init__(self) -> None:
        self._url = settings.DEXSCREENER_API

    def fetch_token(self, address: str) -> Dict[str, Any]:
        url = self._url.replace("{address}", address)
        last_err: Optional[Exception] = None
        for _ in range(_RETRY):
            try:
                r = httpx.get(url, timeout=_TIMEOUT, headers={"Accept": "application/json"})
                r.raise_for_status()
                data = r.json()
                pairs = data.get("pairs") or []
                if not pairs:
                    return {"ok": False, "error": "no_pairs_found", "pairs": []}
                # 优先 SOL 链对；取流动性最高的
                sol_pairs = [p for p in pairs if (p.get("chainId") or "").lower() == "solana"]
                pool = sol_pairs or pairs
                pool.sort(key=lambda p: (p.get("liquidity") or {}).get("usd", 0), reverse=True)
                return {"ok": True, "pair": pool[0]}
            except httpx.HTTPStatusError as e:
                last_err = DataSourceError(f"DexScreener HTTP {e.response.status_code}")
            except Exception as e:  # noqa: BLE001
                last_err = DataSourceError(f"DexScreener error: {e}")
            time.sleep(0.25)
        raise last_err or DataSourceError("DexScreener unavailable")


class SolanaRPCClient:
    """Solana 公共 RPC（真实链上数据）：mint 权限 / 前 N 大持仓 / 供应量"""

    def __init__(self, rpc: Optional[str] = None) -> None:
        self._rpc = rpc or settings.SOLANA_RPC

    def _call(self, method: str, params: List[Any]) -> Dict[str, Any]:
        payload = {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}
        last_err: Optional[Exception] = None
        for _ in range(_RETRY):
            try:
                r = httpx.post(self._rpc, json=payload, timeout=_TIMEOUT)
                r.raise_for_status()
                body = r.json()
                if body.get("error"):
                    raise DataSourceError(f"RPC {method} error: {body['error']}")
                return body["result"]
            except Exception as e:  # noqa: BLE001
                last_err = DataSourceError(f"RPC {method} failed: {e}")
            time.sleep(0.2)
        raise last_err or DataSourceError(f"RPC {method} unavailable")

    def fetch_mint(self, mint: str) -> Dict[str, Any]:
        res = self._call("getAccountInfo", [mint, {"encoding": "jsonParsed"}])
        value = res.get("value")
        if value is None:
            return {"ok": False, "error": "account_not_found"}
        parsed = (value.get("data") or {}).get("parsed") or {}
        info = parsed.get("info") or {}
        return {
            "ok": True,
            "supply": info.get("supply"),
            "decimals": info.get("decimals"),
            "mint_authority": info.get("mintAuthority"),
            "freeze_authority": info.get("freezeAuthority"),
            "is_initialized": info.get("isInitialized"),
        }

    def fetch_largest_accounts(self, mint: str, limit: int = 20) -> Dict[str, Any]:
        res = self._call("getTokenLargestAccounts", [mint])
        value = res.get("value") or []
        accounts = []
        for item in value[:limit]:
            accounts.append({
                "address": item.get("address"),
                "ui_amount": item.get("uiAmount"),
                "amount": item.get("amount"),
                "decimals": item.get("decimals"),
            })
        return {"ok": True, "accounts": accounts, "count": len(accounts)}


class BirdeyeClient:
    """Birdeye（可选增强）：token 安全 flag、持币人、地址标签。
    未配置 API Key 时返回明确“需要 Key”状态，不降级为假数据。
    """

    def __init__(self) -> None:
        self._key = settings.BIRDEYE_API_KEY
        self._base = settings.BIRDEYE_API

    @property
    def available(self) -> bool:
        return bool(self._key)

    def fetch_security(self, address: str) -> Dict[str, Any]:
        if not self.available:
            return {"ok": False, "error": "BIRDEYE_API_KEY_required"}
        try:
            r = httpx.get(
                f"{self._base}/defi/token_security?address={address}",
                headers={"X-API-KEY": self._key, "Accept": "application/json"},
                timeout=_TIMEOUT,
            )
            r.raise_for_status()
            return {"ok": True, "data": r.json()}
        except Exception as e:  # noqa: BLE001
            return {"ok": False, "error": f"birdeye failed: {e}"}

    def fetch_holders(self, address: str) -> Dict[str, Any]:
        if not self.available:
            return {"ok": False, "error": "BIRDEYE_API_KEY_required"}
        try:
            r = httpx.get(
                f"{self._base}/defi/token_holder?address={address}&limit=100",
                headers={"X-API-KEY": self._key, "Accept": "application/json"},
                timeout=_TIMEOUT,
            )
            r.raise_for_status()
            return {"ok": True, "data": r.json()}
        except Exception as e:  # noqa: BLE001
            return {"ok": False, "error": f"birdeye failed: {e}"}


# 模块级单例
dex = DexScreenerClient()
rpc = SolanaRPCClient()
birdeye = BirdeyeClient()