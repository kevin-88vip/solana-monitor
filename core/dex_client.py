# -*- coding: utf-8 -*-
"""
行情数据客户端
==============
数据源全部为公开免费接口：
- DexScreener  : 代币最新价、市值、流动性、成交量、买卖笔数、项目方链接（官方X/官网/Telegram）
- GeckoTerminal: 多周期 OHLCV K 线（5m/15m/1h/4h，30m 由 15m 重采样）
- Jupiter     : 价格交叉校验（可选）
- Solana RPC  : 链上持有人（总供应量 + 前 20 大户）
- Birdeye     : 可选（配置 BIRDEYE_API_KEY 后提供持有人总数等增强数据）
"""
from __future__ import annotations

import hashlib
import json
import time
from typing import Any, Dict, List, Optional, Tuple

import pandas as pd
import requests

from config.settings import get_settings
from core.cache import ttl_cache

_TIMEOUT = 8
_SESSION = requests.Session()
_SESSION.headers.update({"User-Agent": "Mozilla/5.0 (SolanaMonitor/1.0)"})

# GeckoTerminal 原生支持的 K 线周期；30m 由 15m 重采样
GECKO_TIMEFRAMES = {"5m", "15m", "1h", "4h"}
TF_MAP = {"5m": "5m", "15m": "15m", "30m": "15m", "1h": "1h", "4h": "4h"}


class DataSourceError(Exception):
    """数据源请求/解析失败。"""


def _get_json(url: str, params: Optional[Dict] = None, headers: Optional[Dict] = None,
              timeout: int = _TIMEOUT) -> Any:
    """带重试的 GET 请求（快速失败：2 次重试，单次 8s 超时）。"""
    last_err: Exception | None = None
    for attempt in range(2):
        try:
            resp = _SESSION.get(url, params=params, headers=headers, timeout=timeout)
            resp.raise_for_status()
            return resp.json()
        except Exception as e:  # noqa: BLE001
            last_err = e
            time.sleep(0.3 * (attempt + 1))
    raise DataSourceError(f"[{url}] 请求失败: {last_err}")


def _post_json(url: str, payload: Dict, timeout: int = _TIMEOUT) -> Any:
    """带重试的 POST JSON-RPC 请求（快速失败：2 次重试）。"""
    last_err: Exception | None = None
    for attempt in range(2):
        try:
            resp = _SESSION.post(url, json=payload, timeout=timeout)
            resp.raise_for_status()
            return resp.json()
        except Exception as e:  # noqa: BLE001
            last_err = e
            time.sleep(0.3 * (attempt + 1))
    raise DataSourceError(f"[{url}] 请求失败: {last_err}")


# ---------------------------------------------------------------------------
# DexScreener
# ---------------------------------------------------------------------------
def dexscreener_pairs(address: str) -> List[Dict[str, Any]]:
    """获取某 Solana 代币的所有交易对。"""
    address = address.strip()
    data = _get_json(f"https://api.dexscreener.com/latest/dex/tokens/{address}")
    return data.get("pairs") or []


def best_pair(address: str) -> Optional[Dict[str, Any]]:
    """从多个交易对中挑选「流动性最高」的 Solana 主交易对。"""
    pairs = dexscreener_pairs(address)
    sol_pairs = [p for p in pairs if p.get("chainId") == "solana"]
    if not sol_pairs:
        return None
    # 按流动性排序（部分新币流动性字段缺失，兜底用成交量）
    def _liq(p: Dict) -> float:
        try:
            return float(p.get("liquidity", {}).get("usd") or 0)
        except (TypeError, ValueError):
            return 0.0

    def _vol(p: Dict) -> float:
        try:
            return float(p.get("volume", {}).get("h24") or 0)
        except (TypeError, ValueError):
            return 0.0

    sol_pairs.sort(key=lambda p: (_liq(p), _vol(p)), reverse=True)
    return sol_pairs[0]


def _safe_float(v: Any, default: float = 0.0) -> float:
    try:
        f = float(v)
        return f if f == f else default  # NaN 处理
    except (TypeError, ValueError):
        return default


@ttl_cache(ttl=45)
def fetch_token_snapshot(address: str) -> Dict[str, Any]:
    """
    汇总 DexScreener 主交易对 + GeckoTerminal 代币信息 + Jupiter 校验价，
    返回统一结构的『代币快照』。任何单项失败都不阻塞整体。
    """
    address = address.strip()
    result: Dict[str, Any] = {
        "address": address,
        "ok": False,
        "errors": [],
        "ts": time.time(),
    }
    pair = best_pair(address)
    if not pair:
        result["errors"].append("DexScreener 未找到该地址的交易对（请确认是 Solana 合约地址）")
        return result

    try:
        base = pair.get("baseToken") or {}
        result.update({
            "symbol": base.get("symbol", ""),
            "name": base.get("name", ""),
            "dex_id": pair.get("dexId", ""),
            "pair_address": pair.get("pairAddress", ""),
            "pair_url": pair.get("url", ""),
            "pair_created_at": pair.get("pairCreatedAt") or 0,
            "price_usd": _safe_float(pair.get("priceUsd")),
            "price_native": _safe_float(pair.get("priceNative")),
            "market_cap": _safe_float(pair.get("marketCap")),
            "fdv": _safe_float(pair.get("fdv")),
            "liquidity_usd": _safe_float((pair.get("liquidity") or {}).get("usd")),
            "liquidity_base": _safe_float((pair.get("liquidity") or {}).get("base")),
            "liquidity_quote": _safe_float((pair.get("liquidity") or {}).get("quote")),
            "volume_h24": _safe_float((pair.get("volume") or {}).get("h24")),
            "volume_h6": _safe_float((pair.get("volume") or {}).get("h6")),
            "volume_h1": _safe_float((pair.get("volume") or {}).get("h1")),
            "volume_m5": _safe_float((pair.get("volume") or {}).get("m5")),
            "price_change_m5": _safe_float((pair.get("priceChange") or {}).get("m5")),
            "price_change_h1": _safe_float((pair.get("priceChange") or {}).get("h1")),
            "price_change_h6": _safe_float((pair.get("priceChange") or {}).get("h6")),
            "price_change_h24": _safe_float((pair.get("priceChange") or {}).get("h24")),
            "txns": pair.get("txns") or {},
            "labels": pair.get("labels") or [],
            "quote_symbol": (pair.get("quoteToken") or {}).get("symbol", "SOL"),
            "info": pair.get("info") or {},
        })
        result["ok"] = result["price_usd"] > 0 or result["liquidity_usd"] > 0
    except Exception as e:  # noqa: BLE001
        result["errors"].append(f"DexScreener 解析失败: {e}")

    # 项目方链接（官方 X / 官网 / Telegram）——来自 DexScreener info
    info = result.get("info") or {}
    socials = info.get("socials") or []
    websites = info.get("websites") or []
    twitter_urls = [s.get("url", "") for s in socials if (s.get("type") == "twitter" and s.get("url"))]
    telegram_urls = [s.get("url", "") for s in socials if (s.get("type") == "telegram" and s.get("url"))]
    website_urls = [w.get("url", "") for w in websites if w.get("url")]
    result["official"] = {
        "twitter": twitter_urls,
        "telegram": telegram_urls,
        "websites": website_urls,
        "description": info.get("description", ""),
    }

    # GeckoTerminal 代币信息（补图标/名称）
    try:
        gt_info = geckoterminal_token_info(address)
        if gt_info:
            result.setdefault("official", {})
            result["image_url"] = gt_info.get("image_url", "")
            result["name"] = result.get("name") or gt_info.get("name", "")
            result["symbol"] = result.get("symbol") or gt_info.get("symbol", "")
    except DataSourceError as e:
        result["errors"].append(str(e))

    # Jupiter 价格交叉校验
    try:
        jup = jupiter_price(address)
        if jup is not None:
            result["jupiter_price"] = jup
    except DataSourceError:
        pass

    return result


# ---------------------------------------------------------------------------
# GeckoTerminal：K 线 / 代币信息
# ---------------------------------------------------------------------------
def _gt_pool_lookup(pair_address: str) -> str:
    """GeckoTerminal 用 net-pool 形式标识池子：solana_{pair_address}。"""
    return f"solana_{pair_address}"


def geckoterminal_token_info(address: str) -> Optional[Dict[str, Any]]:
    """代币元信息（名称/图标等）。"""
    try:
        data = _get_json(f"https://api.geckoterminal.com/api/v2/networks/solana/tokens/{address}")
        token = (data.get("data") or {}).get("attributes") or {}
        return {
            "name": token.get("name", ""),
            "symbol": token.get("symbol", ""),
            "image_url": token.get("image_url", ""),
        }
    except DataSourceError:
        return None


def fetch_ohlcv(pair_address: str, timeframe: str, limit: int = 200) -> pd.DataFrame:
    """
    获取多周期 OHLCV。
    timeframe: 5m / 15m / 30m / 1h / 4h
    30m 由 15m K 线重采样得到（GeckoTerminal 不直接支持 30m）。
    返回 DataFrame: [timestamp, open, high, low, close, volume]（时间升序）。
    """
    tf = TF_MAP.get(timeframe, timeframe)
    if tf not in GECKO_TIMEFRAMES:
        raise DataSourceError(f"不支持的周期: {timeframe}")

    url = (f"https://api.geckoterminal.com/api/v2/networks/solana/pools/"
           f"{_gt_pool_lookup(pair_address)}/ohlcv/{tf}")
    data = _get_json(url, params={"limit": limit, "aggregate": 1, "currency": "usd"})
    ohlcv = (data.get("data") or {}).get("attributes", {}).get("ohlcv_list") or []
    # ohlcv_list 每行: [timestamp, open, high, low, close, volume, quote_volume]
    rows = []
    for row in ohlcv:
        if not row or len(row) < 6:
            continue
        rows.append({
            "timestamp": int(row[0]),
            "open": _safe_float(row[1]),
            "high": _safe_float(row[2]),
            "low": _safe_float(row[3]),
            "close": _safe_float(row[4]),
            "volume": _safe_float(row[5]),
        })
    if not rows:
        return pd.DataFrame(columns=["timestamp", "open", "high", "low", "close", "volume"])
    df = pd.DataFrame(rows).sort_values("timestamp").drop_duplicates("timestamp").reset_index(drop=True)

    if timeframe == "30m":
        df = _resample_ohlcv(df, "30min")
    return df


def _resample_ohlcv(df: pd.DataFrame, rule: str) -> pd.DataFrame:
    """按 rule（如 30min）重采样 OHLCV。"""
    if df.empty:
        return df
    tmp = df.copy()
    tmp["datetime"] = pd.to_datetime(tmp["timestamp"], unit="s", utc=True)
    tmp = tmp.set_index("datetime")
    agg = tmp.resample(rule).agg(
        open=("open", "first"),
        high=("high", "max"),
        low=("low", "min"),
        close=("close", "last"),
        volume=("volume", "sum"),
    ).dropna(subset=["open"])
    agg = agg.reset_index()
    agg["timestamp"] = agg["datetime"].astype("int64") // 10**9
    return agg[["timestamp", "open", "high", "low", "close", "volume"]].reset_index(drop=True)


# ---------------------------------------------------------------------------
# Jupiter 价格（可选校验）
# ---------------------------------------------------------------------------
def jupiter_price(address: str) -> Optional[float]:
    """Jupiter 价格接口（免费、无需 Key）。"""
    try:
        data = _get_json("https://price.jup.ag/v6/price", params={"ids": address})
        item = (data.get("data") or {}).get(address)
        if item:
            return _safe_float(item.get("price"))
    except DataSourceError:
        return None
    return None


# ---------------------------------------------------------------------------
# Solana RPC：持有人 / 大户分析
# ---------------------------------------------------------------------------
def solana_rpc(method: str, params: List[Any]) -> Any:
    settings = get_settings()
    payload = {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}
    data = _post_json(settings.solana_rpc_url, payload)
    if "error" in data and data.get("error"):
        raise DataSourceError(f"Solana RPC {method} 错误: {data['error']}")
    return data.get("result")


def rpc_decimals(mint: str) -> int:
    """查询代币小数位。"""
    try:
        supply = solana_rpc("getTokenSupply", [mint])
        return int((supply or {}).get("value", {}).get("decimals", 6))
    except DataSourceError:
        return 6


@ttl_cache(ttl=60)
def fetch_holders(address: str, top_n: int = 20) -> Dict[str, Any]:
    """
    链上持有人信息：
    - total_supply: 总供应量（uiAmount）
    - top_holders: 前 N 大户（地址、占比）
    - concentration: 前 10 大户持仓占比（用于『疑似庄家/控盘』启发式判断）
    - holder_count: 持有人总数（需 Birdeye Key，否则为 None）
    任何失败都不会抛异常，仅标记错误。
    """
    settings = get_settings()
    out: Dict[str, Any] = {"ok": False, "errors": [], "top_holders": [], "concentration_top10": None,
                           "total_supply": None, "holder_count": None, "decimals": None}
    try:
        decimals = rpc_decimals(address)
        out["decimals"] = decimals
        supply = solana_rpc("getTokenSupply", [address])
        out["total_supply"] = _safe_float((supply or {}).get("value", {}).get("uiAmount"))
        accts = solana_rpc("getTokenLargestAccounts", [address])
        accounts = (accts or {}).get("value") or []
        supply_val = out["total_supply"] or 0
        rows = []
        for i, acc in enumerate(accounts[:top_n]):
            amt = _safe_float(acc.get("uiAmount"))
            pct = (amt / supply_val * 100.0) if supply_val else 0.0
            rows.append({"rank": i + 1, "address": acc.get("address", ""), "amount": amt, "pct": pct})
        out["top_holders"] = rows
        top10 = sum(r["pct"] for r in rows[:10])
        out["concentration_top10"] = top10
        out["ok"] = True
    except DataSourceError as e:
        out["errors"].append(str(e))

    # Birdeye 提供持有人总数（可选）
    if settings.birdeye_api_key:
        try:
            url = f"{settings.birdeye_api_url.rstrip('/')}/defi/token_overview"
            data = _get_json(
                url,
                params={"address": address},
                headers={"X-API-KEY": settings.birdeye_api_key},
            )
            d = data.get("data") or {}
            out["holder_count"] = d.get("holder") or d.get("holders")
            if not out["ok"] and d:
                out["ok"] = True
        except DataSourceError as e:
            out["errors"].append(f"Birdeye: {e}")

    return out


def holder_recent_activity(address: str, limit: int = 5) -> List[Dict[str, Any]]:
    """
    大户外围活动（最近 signature 数），用于『动态』展示。
    返回 [{address, recent_txns, last_active_ts}]。
    """
    out = []
    try:
        sigs = solana_rpc("getSignaturesForAddress", [address, {"limit": limit}])
        if sigs:
            last_ts = next((s.get("blockTime") for s in sigs if s.get("blockTime")), None)
            out.append({
                "address": address,
                "recent_txns": len(sigs),
                "last_active_ts": last_ts,
            })
    except DataSourceError:
        pass
    return out