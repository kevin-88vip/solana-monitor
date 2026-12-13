"""Paper Trading 引擎单测（InMemoryStorage 为接口替身，不落库）。"""
import sys
from typing import Any, Dict, List, Optional

sys.path.insert(0, ".")

from core.paper.engine import PaperTradingEngine


class InMemoryStorage:
    """与 PaperStorage 同接口的内存实现（测试替身，非业务 Mock 数据）。"""

    def __init__(self) -> None:
        self.acct: Optional[Dict[str, Any]] = None
        self.positions: List[Dict[str, Any]] = []
        self.trades: List[Dict[str, Any]] = []
        self.decisions: List[Dict[str, Any]] = []
        self.logs: List[Dict[str, Any]] = []
        self._pid = 1
        self._tid = 1
        self._did = 1

    def ensure_account(self, initial_sol: float = 300.0) -> Dict[str, Any]:
        if self.acct is None:
            self.acct = {
                "id": 1, "initial_capital_sol": initial_sol, "initial_capital_usd": 0,
                "balance_usd": 0, "equity_usd": 0, "realized_pnl_usd": 0,
                "positions_count": 0, "status": "active",
            }
        return self.acct

    def update_account(self, account_id: int, fields: Dict[str, Any]) -> Dict[str, Any]:
        self.acct.update({k: v for k, v in fields.items() if k != "updated_at"})
        return self.acct

    def get_account(self) -> Optional[Dict[str, Any]]:
        return self.acct

    def open_positions(self, token_address: Optional[str] = None) -> List[Dict[str, Any]]:
        return [p for p in self.positions if p["status"] == "open" and (not token_address or p["token_address"] == token_address)]

    def all_positions(self, limit: int = 50) -> List[Dict[str, Any]]:
        return self.positions[-limit:]

    def insert_position(self, fields: Dict[str, Any]) -> Dict[str, Any]:
        p = {"id": self._pid, **fields}
        self._pid += 1
        self.positions.append(p)
        return p

    def close_position(self, position_id: int, fields: Dict[str, Any]) -> Dict[str, Any]:
        for p in self.positions:
            if p["id"] == position_id:
                p.update(fields); p["status"] = "closed"
                return p
        raise ValueError("position not found")

    def insert_trade(self, fields: Dict[str, Any]) -> Dict[str, Any]:
        t = {"id": self._tid, **fields}
        self._tid += 1
        self.trades.append(t)
        return t

    def recent_trades(self, limit: int = 50) -> List[Dict[str, Any]]:
        return self.trades[-limit:]

    def insert_decision(self, fields: Dict[str, Any]) -> Dict[str, Any]:
        dd = {"id": self._did, **fields}
        self._did += 1
        self.decisions.append(dd)
        return dd

    def recent_decisions(self, limit: int = 50) -> List[Dict[str, Any]]:
        return self.decisions[-limit:]

    def add_log(self, level: str, module: str, message: str) -> None:
        self.logs.append({"level": level, "module": module, "message": message})

    def recent_logs(self, limit: int = 50) -> List[Dict[str, Any]]:
        return self.logs[-limit:]


SOL_PRICE = 150.0


def make_engine(storage=None, sol_price=SOL_PRICE):
    st = storage or InMemoryStorage()
    return PaperTradingEngine(st, lambda: sol_price)


def test_initialize_300_sol_account():
    eng = make_engine()
    acct = eng.ensure_ready()
    assert float(acct["initial_capital_usd"]) == 300 * SOL_PRICE
    assert float(acct["balance_usd"]) == 300 * SOL_PRICE


def test_buy_opens_position_and_deducts_balance():
    eng = make_engine()
    eng.ensure_ready()
    before = float(eng.storage.get_account()["balance_usd"])
    res = eng.execute_buy("TOKEN1", "TKN", price=0.01, sol_amount=1000)
    assert res["executed"] is True
    pos = eng.storage.open_positions("TOKEN1")[0]
    assert float(pos["invested_usd"]) == 1000
    after = float(eng.storage.get_account()["balance_usd"])
    assert after < before  # 扣款
    assert eng.storage.recent_trades()[-1]["side"] == "buy"


def test_risk_rejects_oversized_position():
    eng = make_engine()
    eng.ensure_ready()
    snap = eng.account_snapshot(lambda t: 0.01)
    # 申请超过 20% 的仓位应被拒
    res = eng.execute_buy("TOKEN2", "TKN2", price=0.01, sol_amount=snap["equity_usd"])
    assert res["executed"] is False
    assert "超限" in res["reason"]


def test_stop_loss_executes():
    eng = make_engine()
    eng.ensure_ready()
    eng.execute_buy("TOKEN3", "TKN3", price=1.0, sol_amount=1000, sl=0.5, tp=2.0)
    pos = eng.storage.open_positions("TOKEN3")[0]
    # 价格跌到 0.4 -> 触发止损
    closed = eng.check_stop_profit_loss(lambda t: 0.4)
    assert len(closed) == 1
    assert closed[0]["pnl_usd"] < 0
    assert eng.storage.open_positions() == []


def test_take_profit_executes():
    eng = make_engine()
    eng.ensure_ready()
    eng.execute_buy("TOKEN4", "TKN4", price=1.0, sol_amount=1000, sl=0.2, tp=2.0)
    closed = eng.check_stop_profit_loss(lambda t: 2.5)
    assert len(closed) == 1
    assert closed[0]["pnl_usd"] > 0
    assert float(eng.storage.get_account()["realized_pnl_usd"]) > 0


def test_equity_snapshot_counts_unrealized():
    eng = make_engine()
    eng.ensure_ready()
    eng.execute_buy("TOKEN5", "TKN5", price=1.0, sol_amount=1000)
    prices = {"TOKEN5": 2.0}
    snap = eng.account_snapshot(lambda t: prices.get(t))
    assert snap["unrealized_pnl_usd"] > 0
    assert snap["equity_usd"] > snap["balance_usd"]