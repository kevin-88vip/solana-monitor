"""Supabase 持久化层：账户 / 持仓 / 交易 / 决策 / 日志。

使用技能提供的 supabase_client 模板（service_role_key 优先，绕过 RLS）。
所有操作捕获 APIError 并向上抛出，禁止静默吞错或伪造数据。
"""
from __future__ import annotations

import os
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from postgrest.exceptions import APIError

from src.storage.database.supabase_client import get_supabase_client


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


class PaperStorage:
    """所有云存储操作的真实实现（Supabase/PostgREST）。"""

    def __init__(self) -> None:
        self.client = get_supabase_client()  # service_role_key -> 绕过 RLS

    # ---- 账户 ----
    def ensure_account(self, initial_sol: float = 300.0) -> Dict[str, Any]:
        try:
            resp = self.client.table("paper_account").select("*").limit(1).execute()
            rows = resp.data or []
            if rows:
                return rows[0]
            # 首次运行：插入初始账户（USD 由 SOL 现价换算，调用方传入）
            ins = self.client.table("paper_account").insert(
                {
                    "initial_capital_sol": initial_sol,
                    "initial_capital_usd": 0,
                    "balance_usd": 0,
                    "equity_usd": 0,
                    "realized_pnl_usd": 0,
                    "positions_count": 0,
                    "status": "active",
                }
            ).execute()
            return ins.data[0]
        except APIError as e:
            raise Exception(f"account 初始化失败: {e.message}")

    def update_account(self, account_id: int, fields: Dict[str, Any]) -> Dict[str, Any]:
        try:
            resp = (
                self.client.table("paper_account")
                .update({**fields, "updated_at": _now()})
                .eq("id", account_id)
                .execute()
            )
            if not resp.data:
                raise Exception(f"account 更新失败(id={account_id})")
            return resp.data[0]
        except APIError as e:
            raise Exception(f"account 更新失败: {e.message}")

    def get_account(self) -> Optional[Dict[str, Any]]:
        try:
            resp = self.client.table("paper_account").select("*").limit(1).execute()
            return resp.data[0] if resp.data else None
        except APIError as e:
            raise Exception(f"account 查询失败: {e.message}")

    # ---- 持仓 ----
    def open_positions(self, token_address: Optional[str] = None) -> List[Dict[str, Any]]:
        try:
            q = (
                self.client.table("paper_positions")
                .select("*")
                .eq("status", "open")
                .order("opened_at", desc=True)
            )
            if token_address:
                q = q.eq("token_address", token_address)
            resp = q.limit(1000).execute()
            return resp.data or []
        except APIError as e:
            raise Exception(f"持仓查询失败: {e.message}")

    def all_positions(self, limit: int = 50) -> List[Dict[str, Any]]:
        try:
            resp = (
                self.client.table("paper_positions")
                .select("*")
                .order("opened_at", desc=True)
                .limit(limit)
                .execute()
            )
            return resp.data or []
        except APIError as e:
            raise Exception(f"持仓查询失败: {e.message}")

    def insert_position(self, fields: Dict[str, Any]) -> Dict[str, Any]:
        try:
            resp = self.client.table("paper_positions").insert(fields).execute()
            return resp.data[0]
        except APIError as e:
            raise Exception(f"开仓失败: {e.message}")

    def close_position(self, position_id: int, fields: Dict[str, Any]) -> Dict[str, Any]:
        try:
            resp = (
                self.client.table("paper_positions")
                .update({**fields, "status": "closed", "closed_at": _now()})
                .eq("id", position_id)
                .execute()
            )
            if not resp.data:
                raise Exception(f"平仓失败(id={position_id})")
            return resp.data[0]
        except APIError as e:
            raise Exception(f"平仓失败: {e.message}")

    # ---- 交易流水 ----
    def insert_trade(self, fields: Dict[str, Any]) -> Dict[str, Any]:
        try:
            resp = self.client.table("paper_trades").insert(fields).execute()
            return resp.data[0]
        except APIError as e:
            raise Exception(f"记录成交失败: {e.message}")

    def recent_trades(self, limit: int = 50) -> List[Dict[str, Any]]:
        try:
            resp = (
                self.client.table("paper_trades")
                .select("*")
                .order("created_at", desc=True)
                .limit(limit)
                .execute()
            )
            return resp.data or []
        except APIError as e:
            raise Exception(f"成交查询失败: {e.message}")

    # ---- 决策 ----
    def insert_decision(self, fields: Dict[str, Any]) -> Dict[str, Any]:
        try:
            resp = self.client.table("paper_decisions").insert(fields).execute()
            return resp.data[0]
        except APIError as e:
            raise Exception(f"记录决策失败: {e.message}")

    def recent_decisions(self, limit: int = 50) -> List[Dict[str, Any]]:
        try:
            resp = (
                self.client.table("paper_decisions")
                .select("*")
                .order("created_at", desc=True)
                .limit(limit)
                .execute()
            )
            return resp.data or []
        except APIError as e:
            raise Exception(f"决策查询失败: {e.message}")

    # ---- 日志 ----
    def add_log(self, level: str, module: str, message: str) -> None:
        try:
            self.client.table("paper_logs").insert(
                {"level": level, "module": module, "message": message}
            ).execute()
        except APIError as e:
            # 日志失败不应阻断交易主流程，但仍要显式暴露（打印，不伪造）
            print(f"[paper_logs] 写入失败: {e.message}")

    def recent_logs(self, limit: int = 50) -> List[Dict[str, Any]]:
        try:
            resp = (
                self.client.table("paper_logs")
                .select("*")
                .order("created_at", desc=True)
                .limit(limit)
                .execute()
            )
            return resp.data or []
        except APIError as e:
            raise Exception(f"日志查询失败: {e.message}")