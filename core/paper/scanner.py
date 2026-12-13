"""候选池扫描 + 自主交易循环（真实 DexScreener 数据驱动）。

扫描规则：
- 候选来源：DexScreener Boosted 榜（/token-boosts/top）+ 新上架代币（/latest/dex/tokens）
- 过滤：流动性下限、已持仓/冷却中跳过、未能获取真实行情跳过（不猜价）
- 对候选逐个跑多智能体流水线，仅 BRAIN 给出买入且通过风控时模拟下单
"""
from __future__ import annotations

import time
from typing import Any, Callable, Dict, List, Optional

import httpx

from core.multi.wrappers import get_token_snapshot, get_birdeye_security
from core.paper.engine import PaperTradingEngine
from core.paper.storage import PaperStorage
from core.paper import notify

DEXSCREENER_BASE = "https://api.dexscreener.com"
GECKO_BASE = "https://api.geckoterminal.com/api/v2/networks/solana"
# Jupiter Tokens API v2（官方文档：station.jup.ag/docs/apis/tokens-api）
# 免费端点 lite-api.jup.ag/tokens/v2；生产端点 api.jup.ag/tokens/v2（更高限频）
JUPITER_LITE_BASE = "https://lite-api.jup.ag/tokens/v2"
JUPITER_API_BASE = "https://api.jup.ag/tokens/v2"
MIN_LIQUIDITY_USD = 20_000.0      # 候选最低流动性
MAX_CANDIDATES_PER_CYCLE = 8      # 每轮最多深度分析候选数
ALLOCATION_PCT = 0.12             # 每笔买入约占账户权益 12%（配合 20% 上限更保守）


def _gecko_quote(token: str) -> Optional[Dict[str, Any]]:
    """GeckoTerminal 单币真实报价（DexScreener 缺失时的兜底）。"""
    try:
        resp = httpx.get(
            f"{GECKO_BASE}/tokens/{token}/pools",
            params={"sort": "h24_volume_usd_desc", "limit": "1"},
            timeout=8,
            headers={"Accept": "application/json"},
        )
        if resp.status_code != 200:
            return None
        data = (resp.json().get("data") or [])
        if not data:
            return None
        attrs = data[0].get("attributes") or {}
        price = float(attrs.get("price_usd") or 0)
        if not price:
            return None
        return {
            "price_usd": price,
            "liquidity_usd": float(attrs.get("reserve_in_usd") or 0),
            "symbol": ((attrs.get("base_token") or {}).get("symbol") or token[:8]),
        }
    except Exception:  # noqa: BLE001
        return None


def fetch_sol_price() -> Optional[float]:
    snap = get_token_snapshot("So11111111111111111111111111111111111111112")  # Wrapped SOL
    if snap and snap.get("price_usd"):
        return float(snap["price_usd"])
    return None


def fetch_token_price(token: str) -> Optional[float]:
    """DexScreener 优先，失败用 GeckoTerminal 真实报价兜底。"""
    snap = get_token_snapshot(token)
    if snap and snap.get("price_usd"):
        return float(snap["price_usd"])
    q = _gecko_quote(token)
    if q and q.get("price_usd"):
        return float(q["price_usd"])
    return None


class PaperScanner:
    def __init__(
        self,
        engine: PaperTradingEngine,
        pipeline_runner: Callable[[str], Dict[str, Any]],
        min_liquidity_usd: float = MIN_LIQUIDITY_USD,
        max_candidates: int = MAX_CANDIDATES_PER_CYCLE,
        allocation_pct: float = ALLOCATION_PCT,
    ) -> None:
        self.engine = engine
        self.pipeline_runner = pipeline_runner
        self.min_liquidity_usd = min_liquidity_usd
        self.max_candidates = max_candidates
        self.allocation_pct = allocation_pct

    # ---- 候选池（真实数据源：GeckoTerminal 新池/热池 + DexScreener 精确定价）----
    @staticmethod
    def _extract_token_addresses(data: Any) -> List[str]:
        """兼容 DexScreener 公开接口的多种返回结构（list 或 object 容器）。"""
        out: List[str] = []
        if isinstance(data, list):
            for item in data:
                if isinstance(item, dict) and item.get("tokenAddress"):
                    out.append(item["tokenAddress"])
            return out
        if isinstance(data, dict):
            for key in ("pairs", "tokens", "boosts", "results", "data"):
                arr = data.get(key)
                if isinstance(arr, list):
                    for item in arr:
                        if isinstance(item, dict):
                            ta = item.get("tokenAddress")
                            if not ta and isinstance(item.get("pair"), dict):
                                ta = item["pair"].get("tokenAddress")
                            if ta:
                                out.append(ta)
                    if out:
                        break
        return out

    @staticmethod
    def _extract_mints(data: Any, label: str = "") -> List[str]:
        """从 Jupiter Tokens API v2 响应中提取 mint 地址，兼容对象数组/字符串数组/纯地址串。"""
        if isinstance(data, str):
            try:
                import json as _json

                data = _json.loads(data)
            except Exception:  # noqa: BLE001
                return []
        if not isinstance(data, list):
            return []
        out: List[str] = []
        for item in data:
            if isinstance(item, str):
                s = item.strip()
                if s.startswith("So"):
                    out.append(s)
            elif isinstance(item, dict):
                addr = str(item.get("address") or item.get("mint") or item.get("mintAddress") or "").strip()
                if addr.startswith("So"):
                    out.append(addr)
        if label:
            # 去重保序
            seen = set()
            dedup = []
            for a in out:
                if a not in seen:
                    seen.add(a)
                    dedup.append(a)
            out = dedup
        return out[:80]

    def fetch_jupiter_tokens(self, kind: str = "new") -> List[str]:
        """Jupiter Tokens API v2：Solana 专属、免费、无需 Key。
        new=recent 最近新币；trending=toptrending/1h 近 1 小时热门币。返回 mint 地址数组。"""
        try:
            if kind == "new":
                path = "/recent"
            else:
                path = "/toptrending/1h?limit=50"
            data = None
            last_err = None
            for base in (JUPITER_LITE_BASE, JUPITER_API_BASE):
                try:
                    resp = httpx.get(
                        f"{base}{path}",
                        timeout=10,
                        headers={
                            "Accept": "application/json",
                            "User-Agent": "Mozilla/5.0 (compatible; SolanaMonitor/1.0)",
                        },
                    )
                    if resp.status_code == 200:
                        data = resp.json()
                        break
                    last_err = f"HTTP {resp.status_code}"
                except Exception as e:  # noqa: BLE001
                    last_err = repr(e)
                    continue
            if data is None:
                self.engine.storage.add_log("WARN", "scanner", f"Jupiter v2 {kind} 失败: {last_err}")
                return []
            return self._extract_mints(data, label=kind)
        except Exception as e:  # noqa: BLE001
            self.engine.storage.add_log("WARN", "scanner", f"Jupiter v2 {kind} 失败: {e}")
            return []

    def fetch_dex_batch(self, addresses: List[str]) -> Dict[str, Dict[str, Any]]:
        """DexScreener 批量取价：每 30 地址一组，返回 {token_address: snapshot}。
        仅返回真实行情，未取到/异常不伪造。"""
        out: Dict[str, Dict[str, Any]] = {}
        for i in range(0, len(addresses), 30):
            chunk = addresses[i : i + 30]
            try:
                resp = httpx.get(
                    f"{DEXSCREENER_BASE}/latest/dex/tokens/{','.join(chunk)}",
                    timeout=12,
                    headers={"Accept": "application/json"},
                )
                if resp.status_code != 200:
                    continue
                pairs = (resp.json().get("pairs") or [])
                best: Dict[str, Dict[str, Any]] = {}
                for p in pairs:
                    base = p.get("baseToken") or {}
                    addr = base.get("address")
                    if not addr:
                        continue
                    liq = float((p.get("liquidity") or {}).get("usd") or 0)
                    price = float(p.get("priceUsd") or 0)
                    prev = best.get(addr)
                    if not prev or liq > prev.get("liquidity_usd", 0):
                        best[addr] = {
                            "token_address": addr,
                            "symbol": base.get("symbol") or addr[:8],
                            "price_usd": price,
                            "liquidity_usd": liq,
                            "price_source": "dexscreener",
                        }
                out.update(best)
            except Exception:  # noqa: BLE001
                continue
        return out

    def fetch_gecko_pools(self, kind: str = "new") -> List[Dict[str, Any]]:
        """GeckoTerminal 真实池：new_pools（新上）或 h24 交易量排序 pools（热门）。"""
        try:
            url = f"{GECKO_BASE}/new_pools" if kind == "new" else f"{GECKO_BASE}/pools?sort=h24_volume_usd_desc"
            resp = httpx.get(url, timeout=10, headers={"Accept": "application/json"})
            if resp.status_code != 200:
                self.engine.storage.add_log("WARN", "scanner", f"GeckoTerminal {kind} HTTP {resp.status_code}")
                return []
            data = (resp.json().get("data") or [])
            out: List[Dict[str, Any]] = []
            for p in data[:60]:
                attrs = p.get("attributes") or {}
                base = attrs.get("base_token") or {}
                addr = base.get("address")
                if not addr:
                    continue
                out.append(
                    {
                        "token_address": addr,
                        "symbol": base.get("symbol") or addr[:8],
                        "price_usd": float(attrs.get("price_usd") or 0),
                        "liquidity_usd": float(attrs.get("reserve_in_usd") or 0),
                    }
                )
            if not out:
                self.engine.storage.add_log("WARN", "scanner", f"GeckoTerminal {kind} 无池数据")
            return out
        except Exception as e:  # noqa: BLE001
            self.engine.storage.add_log("WARN", "scanner", f"GeckoTerminal {kind} 失败: {e}")
            return []

    def fetch_boosted(self) -> List[str]:
        # 旧 DexScreener 免费发现接口已下线(404)；保留此函数仅作兼容，失败静默
        try:
            resp = httpx.get(f"{DEXSCREENER_BASE}/token-boosts/top", timeout=6, headers={"Accept": "application/json"})
            if resp.status_code != 200:
                return []
            return self._extract_token_addresses(resp.json())
        except Exception:  # noqa: BLE001
            return []

    def fetch_latest(self) -> List[str]:
        try:
            resp = httpx.get(f"{DEXSCREENER_BASE}/token-profiles/latest", timeout=6, headers={"Accept": "application/json"})
            if resp.status_code != 200:
                return []
            return self._extract_token_addresses(resp.json())
        except Exception:  # noqa: BLE001
            return []

    def candidates(self) -> List[Dict[str, Any]]:
        held = {p["token_address"] for p in self.engine.storage.open_positions()}
        jup_new = self.fetch_jupiter_tokens("new")
        jup_trend = self.fetch_jupiter_tokens("trending")
        addrs: List[str] = []
        seen: set[str] = set()
        for a in jup_new + jup_trend:
            if a not in seen:
                seen.add(a)
                addrs.append(a)
        # GeckoTerminal 作为候选发现兜底（仅当 Jupiter 无候选时，避免每轮高频请求被 429）
        gecko_pool: Dict[str, Dict[str, Any]] = {}
        if not addrs:
            gecko_new = self.fetch_gecko_pools("new")
            gecko_hot = self.fetch_gecko_pools("hot")
            for c in gecko_new + gecko_hot:
                a = c.get("token_address")
                if a and a not in seen:
                    seen.add(a)
                    addrs.append(a)
                    gecko_pool[a] = c
        self.engine.storage.add_log(
            "INFO", "scanner",
            f"候选源: Jupiter new {len(jup_new)} · trending {len(jup_trend)} · 合计 {len(addrs)}",
        )
        # DexScreener 批量真实取价（每 30 地址一组）
        snapshots = self.fetch_dex_batch(addrs[:90])
        out: List[Dict[str, Any]] = []
        skipped_no_price = 0
        skipped_liquidity = 0
        processed = 0
        for a in addrs:
            if processed >= 60:
                break
            if a in held or self.engine.in_cooldown(a):
                continue
            processed += 1
            snap = snapshots.get(a)
            if not snap or not snap.get("price_usd"):
                gc = gecko_pool.get(a)
                if gc and gc.get("price_usd") and float(gc["price_usd"]) > 0:
                    out.append(
                        {
                            "token_address": a,
                            "symbol": gc.get("symbol") or a[:8],
                            "price_usd": float(gc["price_usd"]),
                            "liquidity_usd": float(gc.get("liquidity_usd") or 0),
                            "price_source": "geckoterminal",
                        }
                    )
                    if len(out) >= self.max_candidates:
                        break
                    continue
                skipped_no_price += 1
                continue  # 无真实行情，跳过（不猜价）
            liq = float(snap.get("liquidity_usd") or 0)
            if liq < self.min_liquidity_usd:
                skipped_liquidity += 1
                continue
            out.append(snap)
            if len(out) >= self.max_candidates:
                break
        if skipped_no_price or skipped_liquidity:
            self.engine.storage.add_log(
                "INFO", "scanner",
                f"候选过滤：无行情 {skipped_no_price} · 流动性不足 {skipped_liquidity}",
            )
        return out

    # ---- 一轮自主交易循环 ----
    def run_cycle(self) -> Dict[str, Any]:
        storage = self.engine.storage
        try:
            account = self.engine.ensure_ready()
        except RuntimeError as e:
            storage.add_log("ERROR", "scanner", f"账户初始化失败: {e}")
            return {"ok": False, "error": str(e), "trades": []}

        # 1) 持仓估值与止盈止损巡检
        closed = self.engine.check_stop_profit_loss(fetch_token_price)

        # 2) 候选扫描
        cands = self.candidates()
        storage.add_log("INFO", "scanner", f"本轮候选 {len(cands)} 个")
        trades = []
        decisions = []
        for c in cands:
            try:
                result = self.pipeline_runner(c["token_address"])
            except Exception as e:
                storage.add_log("WARN", "scanner", f"流水线失败 {c['symbol']}: {e}")
                continue
            decision = result.get("decision", {}) or {}
            d = {
                "token_address": c["token_address"],
                "symbol": c["symbol"],
                "decision": decision.get("decision", "watch"),
                "score": decision.get("score"),
                "confidence": decision.get("confidence"),
                "priority": decision.get("priority"),
                "reason": str(decision.get("reason", ""))[:255],
                "tp_price": decision.get("tp_price"),
                "sl_price": decision.get("sl_price"),
                "agent_params": result.get("reports", {}),
            }
            try:
                saved = storage.insert_decision(dict(d, agent_params=None))
                d["id"] = saved["id"]
            except Exception:
                d["id"] = None
            decisions.append(d)

            if decision.get("decision") == "buy":
                # 真实行情下的模拟下单（用候选实时价与智体给出的止盈止损）
                tp = decision.get("tp_price")
                sl = decision.get("sl_price")
                try:
                    equity = self.engine.account_snapshot(fetch_token_price)["equity_usd"]
                    amount = equity * self.allocation_pct
                    res = self.engine.execute_buy(
                        token=c["token_address"],
                        symbol=c["symbol"],
                        price=c["price_usd"],
                        sol_amount=amount,
                        tp=float(tp) if tp else None,
                        sl=float(sl) if sl else None,
                        reason=str(decision.get("reason", ""))[:180],
                        decision_id=d.get("id"),
                    )
                    trades.append(res)
                    if res.get("executed"):
                        notify.send(
                            f"🟢 <b>模拟买入</b> {c['symbol']}\n"
                            f"价格 ${c['price_usd']:,.6g} | 投入 ${amount:,.2f}\n"
                            f"TP={tp or '-'} SL={sl or '-'}\n"
                            f"{str(decision.get('reason', ''))[:120]}"
                        )
                except Exception as e:
                    storage.add_log("WARN", "engine", f"买入执行失败 {c['symbol']}: {e}")

        # 3) 快照审计日志
        try:
            snap = self.engine.account_snapshot(fetch_token_price, account=None)
            storage.add_log(
                "INFO", "scanner",
                f"轮询完成：权益 ${snap['equity_usd']:,.2f}（{snap['pnl_pct']:+.2f}%）"
                f" | 持仓 {len(snap['positions'])} | 本轮买入 {sum(1 for t in trades if t.get('executed'))}",
            )
        except Exception:
            pass
        return {"ok": True, "candidates": len(cands), "decisions": decisions, "trades": trades, "closed": closed}