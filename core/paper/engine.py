"""Paper Trading 引擎：300 SOL 模拟资金，真实行情驱动的模拟下单/持仓/止盈止损。

原则：
- 仅模拟记账（不会动用真实钱包资金），但所有价格来自真实数据源。
- 资金/仓位/风控严格校验，绝不超卖。
- 数据不可用时明确报错，绝不伪造行情。
"""
from __future__ import annotations

import time
from typing import Any, Callable, Dict, List, Optional

from core.paper.storage import PaperStorage

# 风控常量
DEFAULT_INITIAL_SOL = 300.0
SLIPPAGE = 0.015          # 模拟滑点 1.5%
FEE_RATE = 0.001          # 模拟手续费 0.1%
MAX_POSITION_PCT = 0.20   # 单笔仓位不超过账户权益 20%
MAX_POSITIONS = 10        # 最大同时持仓数
COOLDOWN_SECONDS = 300    # 同一代币冷却 5 分钟
MIN_USD = 10.0            # 单笔最小下单金额（USD）


class PaperTradingEngine:
    def __init__(
        self,
        storage: PaperStorage,
        sol_price_provider: Callable[[], Optional[float]],
        slippage: float = SLIPPAGE,
        fee_rate: float = FEE_RATE,
        max_position_pct: float = MAX_POSITION_PCT,
        max_positions: int = MAX_POSITIONS,
        cooldown_seconds: int = COOLDOWN_SECONDS,
        min_usd: float = MIN_USD,
    ) -> None:
        self.storage = storage
        self.sol_price_provider = sol_price_provider
        self.slippage = slippage
        self.fee_rate = fee_rate
        self.max_position_pct = max_position_pct
        self.max_positions = max_positions
        self.cooldown_seconds = cooldown_seconds
        self.min_usd = min_usd
        self._last_trade_at: Dict[str, float] = {}

    # ---- 账户 ----
    def ensure_ready(self) -> Dict[str, Any]:
        """确保账户存在并已按当前 SOL 价格注入初始资金（首启）。"""
        acct = self.storage.ensure_account(DEFAULT_INITIAL_SOL)
        sol_price = self.sol_price_provider()
        if sol_price is None:
            raise RuntimeError("无法获取 SOL/USD 价格，账户初始化被中止（暂无真实行情）")
        if acct.get("initial_capital_usd") in (None, 0):
            initial_usd = DEFAULT_INITIAL_SOL * sol_price
            acct = self.storage.update_account(
                acct["id"],
                {
                    "initial_capital_usd": round(initial_usd, 6),
                    "balance_usd": round(initial_usd, 6),
                    "equity_usd": round(initial_usd, 6),
                },
            )
            msg = f"账户初始化：300 SOL ≈ ${initial_usd:,.2f}（SOL=${sol_price:,.2f}）"
            self.storage.add_log("INFO", "engine", msg)
            print(f"[paper/engine] {msg}")
        return acct

    def account_snapshot(self, resolve_price: Callable[[str], Optional[float]], account: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        acct = account or self.storage.get_account()
        if acct is None:
            raise RuntimeError("账户不存在（初始化失败）")
        positions = self.storage.open_positions()
        unrealized = 0.0
        current_prices: Dict[str, float] = {}
        for p in positions:
            price = resolve_price(p["token_address"])
            if price is not None:
                current_prices[p["token_address"]] = price
                unrealized += float(p["quantity"]) * price - float(p["invested_usd"])
        equity = float(acct.get("balance_usd") or 0) + unrealized
        initial_usd = float(acct.get("initial_capital_usd") or 0) or (DEFAULT_INITIAL_SOL * (self.sol_price_provider() or 0))
        pnl = equity - initial_usd
        pnl_pct = (pnl / initial_usd * 100.0) if initial_usd else 0.0
        return {
            "account": acct,
            "positions": positions,
            "balance_usd": float(acct.get("balance_usd") or 0),
            "unrealized_pnl_usd": round(unrealized, 4),
            "realized_pnl_usd": float(acct.get("realized_pnl_usd") or 0),
            "equity_usd": round(equity, 4),
            "initial_capital_usd": round(initial_usd, 4),
            "pnl_usd": round(pnl, 4),
            "pnl_pct": round(pnl_pct, 4),
            "current_prices": current_prices,
        }

    # ---- 风控 ----
    def in_cooldown(self, token: str) -> bool:
        last = self._last_trade_at.get(token, 0)
        return (time.time() - last) < self.cooldown_seconds

    def check_risk(self, sol_amount: float) -> Optional[str]:
        acct = self.storage.get_account()
        if acct is None:
            return "账户不存在"
        balance = float(acct.get("balance_usd") or 0)
        if sol_amount > balance * self.max_position_pct:
            return f"单笔仓位超限（{self.max_position_pct:.0%} 上限）"
        if sol_amount < self.min_usd:
            return f"下单金额低于最小金额 ${self.min_usd}"
        positions = self.storage.open_positions()
        if len(positions) >= self.max_positions:
            return f"持仓数量已达上限 {self.max_positions}"
        return None

    # ---- 交易执行 ----
    def execute_buy(
        self,
        token: str,
        symbol: str,
        price: float,
        sol_amount: float,
        tp: Optional[float] = None,
        sl: Optional[float] = None,
        reason: str = "",
        decision_id: Optional[int] = None,
    ) -> Dict[str, Any]:
        if price <= 0:
            raise ValueError(f"无效买入价格: {price}")
        risk = self.check_risk(sol_amount)
        if risk:
            self.storage.add_log("WARN", "engine", f"拒绝买入 {symbol}({token[:8]}): {risk}")
            return {"executed": False, "reason": risk}

        acct = self.storage.ensure_account(DEFAULT_INITIAL_SOL)
        balance = float(acct.get("balance_usd") or 0)
        if sol_amount > balance:
            sol_amount = balance * self.max_position_pct
        if sol_amount <= 0 or sol_amount < self.min_usd:
            return {"executed": False, "reason": "资金不足"}

        quantity = sol_amount / price * (1 - self.slippage)
        realized_cost = sol_amount + sol_amount * self.fee_rate
        new_balance = balance - realized_cost
        pos = self.storage.insert_position(
            {
                "token_address": token,
                "symbol": symbol,
                "entry_price_usd": price,
                "quantity": quantity,
                "invested_usd": sol_amount,
                "stop_loss_price": sl,
                "take_profit_price": tp,
                "status": "open",
            }
        )
        self.storage.update_account(
            acct["id"],
            {
                "balance_usd": round(new_balance, 6),
                "positions_count": len(self.storage.open_positions()),
            },
        )
        trade = self.storage.insert_trade(
            {
                "token_address": token,
                "symbol": symbol,
                "side": "buy",
                "price_usd": price,
                "quantity": quantity,
                "cost_usd": round(sol_amount, 6),
                "reason": reason,
                "decision_id": decision_id,
            }
        )
        self._last_trade_at[token] = time.time()
        self.storage.add_log(
            "INFO", "engine",
            f"买入 {symbol}: {quantity:.6g} @ ${price:.6g}（投入 ${sol_amount:,.2f}），TP={tp or '-'} SL={sl or '-'}",
        )
        return {"executed": True, "position": pos, "trade": trade, "balance_after": new_balance}

    def execute_sell(
        self,
        position: Dict[str, Any],
        price: float,
        reason: str = "",
        decision_id: Optional[int] = None,
    ) -> Dict[str, Any]:
        if price <= 0:
            raise ValueError(f"无效卖出价格: {price}")
        qty = float(position["quantity"])
        invested = float(position["invested_usd"])
        proceeds = qty * price * (1 - self.slippage) - qty * price * self.fee_rate
        pnl_usd = proceeds - invested
        pnl_pct = pnl_usd / invested * 100.0 if invested else 0.0

        acct = self.storage.get_account()
        new_balance = (float(acct["balance_usd"]) if acct else 0) + proceeds
        new_realized = (float(acct["realized_pnl_usd"]) if acct else 0) + pnl_usd

        self.storage.close_position(
            position["id"],
            {
                "exit_price_usd": price,
                "pnl_usd": round(pnl_usd, 4),
                "pnl_pct": round(pnl_pct, 4),
            },
        )
        if acct:
            self.storage.update_account(
                acct["id"],
                {
                    "balance_usd": round(new_balance, 6),
                    "realized_pnl_usd": round(new_realized, 4),
                    "positions_count": len(self.storage.open_positions()),
                },
            )
        trade = self.storage.insert_trade(
            {
                "token_address": position["token_address"],
                "symbol": position.get("symbol"),
                "side": reason,
                "price_usd": price,
                "quantity": qty,
                "cost_usd": round(proceeds, 6),
                "reason": reason,
                "decision_id": decision_id,
            }
        )
        self.storage.add_log(
            "INFO", "engine",
            f"{reason} {position.get('symbol')}: {qty:.6g} @ ${price:.6g}，盈亏 {pnl_pct:+.2f}%（${pnl_usd:+,.2f}）",
        )
        return {"executed": True, "pnl_usd": round(pnl_usd, 4), "pnl_pct": round(pnl_pct, 4), "trade": trade, "balance_after": new_balance}

    # ---- 止盈止损巡检 ----
    def check_stop_profit_loss(self, resolve_price: Callable[[str], Optional[float]]) -> List[Dict[str, Any]]:
        closed = []
        for pos in self.storage.open_positions():
            price = resolve_price(pos["token_address"])
            if price is None:
                continue  # 暂无真实价格，本轮回合跳过（不猜测）
            tp = float(pos.get("take_profit_price") or 0)
            sl = float(pos.get("stop_loss_price") or 0)
            if tp and price >= tp:
                closed.append(self.execute_sell(pos, price, "take_profit"))
            elif sl and price <= sl:
                closed.append(self.execute_sell(pos, price, "stop_loss"))
        if closed:
            self.storage.add_log("INFO", "engine", f"止盈/止损巡检平仓 {len(closed)} 笔")
        return closed