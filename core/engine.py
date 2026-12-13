# -*- coding: utf-8 -*-
"""
核心引擎
========
编排一次「刷新周期」：
行情快照 → 多周期 K 线 → 持有人 → AI 建议 → 推送检查。

性能设计（v2）：
- 网络外呼全部并发（快照 / K 线 / 持有人并行，ThreadPoolExecutor）
- 数据源带进程内 TTL 缓存（core.cache），自动刷新窗口内不再重复外呼
- storage / research / 推送等带写操作的部分留在主线程，避免 SQLite 多线程竞争
所有异常都不阻塞整体，逐币记录错误。
"""
from __future__ import annotations

import concurrent.futures as cf
import threading
import time
from typing import Any, Dict, List, Optional

import pandas as pd

from config.settings import Settings, get_settings
from core import ai_advisor, analysis, dex_client, market_client, research as research_mod, storage, telegram_notifier

# 每个币种在每个刷新窗口内共享的 K 线缓存（带 TTL，避免同一窗口重复拉取又保持新鲜）
_ohlcv_cache: Dict[str, Dict[str, pd.DataFrame]] = {}
_ohlcv_cache_addr: Optional[str] = None
_ohlcv_cache_ts: float = 0.0
_ohlcv_lock = threading.Lock()
_OHLCV_TTL = 45.0


def _fetch_ohlcv_map(address: str, pair_address: str) -> Dict[str, pd.DataFrame]:
    """获取 5m/15m/30m/1h/4h K 线（单个周期失败不影响其他周期）。"""
    global _ohlcv_cache, _ohlcv_cache_addr, _ohlcv_cache_ts
    with _ohlcv_lock:
        if (_ohlcv_cache_addr == address and address in _ohlcv_cache
                and (time.time() - _ohlcv_cache_ts) < _OHLCV_TTL):
            return {k: v.copy() for k, v in _ohlcv_cache[address].items()}
    out: Dict[str, pd.DataFrame] = {}
    for tf in ["5m", "15m", "30m", "1h", "4h"]:
        try:
            df = dex_client.fetch_ohlcv(pair_address, tf, limit=200)
            if df is not None and not df.empty:
                out[tf] = df
        except Exception:  # noqa: BLE001
            continue
    with _ohlcv_lock:
        _ohlcv_cache = {address: {k: v.copy() for k, v in out.items()}}
        _ohlcv_cache_addr = address
        _ohlcv_cache_ts = time.time()
    return out


def refresh_all(tokens: List[Dict[str, Any]],
                settings: Optional[Settings] = None,
                force_ai: bool = False,
                force_research: bool = False) -> Dict[str, Any]:
    """
    执行一次完整刷新（并发优化版）。
    tokens: storage.list_tokens() 返回的列表
    """
    s = settings or get_settings()
    snapshots: Dict[str, Dict[str, Any]] = {}
    ohlcv_maps: Dict[str, Dict[str, pd.DataFrame]] = {}
    holders_maps: Dict[str, Dict[str, Any]] = {}
    metrics_map: Dict[str, Dict[str, Any]] = {}
    rule_map: Dict[str, Dict[str, Any]] = {}
    advice_map: Dict[str, Dict[str, Any]] = {}
    errors: List[str] = []

    # ---- 1) 并行拉取行情快照 ----
    if tokens:
        with cf.ThreadPoolExecutor(max_workers=max(4, min(8, len(tokens)))) as ex:
            futs = {ex.submit(dex_client.fetch_token_snapshot, t["address"]): t for t in tokens}
            for fut in cf.as_completed(futs):
                t = futs[fut]
                addr = t["address"]
                try:
                    snap = fut.result()
                except Exception as e:  # noqa: BLE001
                    snap = {"ok": False, "errors": [f"{type(e).__name__}: {e}"]}
                if not snap.get("ok"):
                    errors.append(f"{addr[:8]}: {snap.get('errors', ['未知错误'])}")
                snapshots[addr] = snap

    # ---- 2) 并行拉取 K 线 + 持有人 ----
    ok_items = [(addr, snap) for addr, snap in snapshots.items() if snap.get("ok")]
    if ok_items:
        with cf.ThreadPoolExecutor(max_workers=max(6, min(12, len(ok_items) * 2))) as ex:
            mapping: Dict[cf.Future, tuple] = {}
            for addr, snap in ok_items:
                if snap.get("pair_address"):
                    mapping[ex.submit(_fetch_ohlcv_map, addr, snap["pair_address"])] = ("ohlcv", addr)
                mapping[ex.submit(dex_client.fetch_holders, addr, 20)] = ("holders", addr)
            for fut in cf.as_completed(mapping):
                kind, addr = mapping[fut]
                try:
                    val = fut.result()
                except Exception as e:  # noqa: BLE001
                    val = {"ok": False, "errors": [str(e)], "top_holders": [],
                           "concentration_top10": None} if kind == "holders" else {}
                if kind == "ohlcv":
                    ohlcv_maps[addr] = val or {}
                else:
                    holders_maps[addr] = val

    # ---- 3) 主线程：落库 + 自动检索 + 指标/规则（带写操作，避免 SQLite 竞争） ----
    for addr, snap in ok_items:
        try:
            storage.save_snapshot(addr, {k: snap.get(k) for k in
                                         ["price_usd", "market_cap", "liquidity_usd", "volume_h24",
                                          "price_change_m5", "price_change_h1", "price_change_h6", "price_change_h24"]})
            try:
                research_data = research_mod.run_research(
                    addr, symbol=snap.get("symbol", ""), name=snap.get("name", ""), force=force_research
                )
            except Exception as e:  # noqa: BLE001
                research_data = {"summary": f"自动检索失败: {e}"}
            snap["_research"] = research_data

            metrics = analysis.build_metrics(snap, ohlcv_maps.get(addr, {}),
                                             holders_maps.get(addr, {}), research_data)
            metrics_map[addr] = metrics
            rule_map[addr] = analysis.rule_advice(metrics, snap)
        except Exception as e:  # noqa: BLE001
            errors.append(f"{addr[:8]}: {type(e).__name__}: {e}")

    # ---- 4) AI 建议（LLM 节流：默认每 10 分钟/币 一次，force_ai 强制） ----
    ai_minutes = int(getattr(s, "ai_refresh_minutes", 10))
    for addr, snap in snapshots.items():
        if addr not in metrics_map:
            continue
        last_ts = float(storage.kv_get(f"llm_ts_{addr}", "0") or 0)
        do_llm = force_ai or (time.time() - last_ts) > ai_minutes * 60
        try:
            if do_llm:
                advice = ai_advisor.ai_advice(metrics_map[addr], snap)
                if advice.get("source") == "llm":
                    storage.kv_set(f"llm_ts_{addr}", str(time.time()))
            else:
                advice = rule_map[addr]
        except Exception as e:  # noqa: BLE001
            advice = rule_map[addr]
            advice["llm_error"] = str(e)
        advice_map[addr] = advice

    # ---- 5) 大盘 + 政策 ----
    btc_info: Dict[str, Any] = {"abnormal": False}
    try:
        btc_snap = market_client.fetch_btc_snapshot()
        btc_info = market_client.evaluate_btc_market(btc_snap)
    except Exception as e:  # noqa: BLE001
        errors.append(f"btc: {e}")
    policy_news: List[Dict[str, Any]] = []
    try:
        policy_news = market_client.fetch_policy_news(limit=5)
    except Exception:  # noqa: BLE001
        pass

    # ---- 6) 推送 ----
    sent = telegram_notifier.push_all_events(
        metrics_map, snapshots, advice_map, btc_info, policy_news, s
    )

    return {
        "snapshots": snapshots,
        "ohlcv_maps": ohlcv_maps,
        "holders_maps": holders_maps,
        "metrics_map": metrics_map,
        "advice_map": advice_map,
        "rule_map": rule_map,
        "btc_info": btc_info,
        "policy_news": policy_news,
        "sent": sent,
        "errors": errors,
    }


def add_token(address: str) -> Dict[str, Any]:
    """添加币种并立即做首次检索（返回 token 记录）。"""
    from core import storage
    address = address.strip()
    storage.add_token(address)
    token = storage.get_token(address)
    return token or {"address": address}