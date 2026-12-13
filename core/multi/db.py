# -*- coding: utf-8 -*-
"""SQLite 知识库：Agent 参数、进化日志（可回滚）、案例、决策记录"""
from __future__ import annotations

import json
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

DATA_DIR = Path(__file__).resolve().parent / "data"
DATA_DIR.mkdir(parents=True, exist_ok=True)
DB_PATH = DATA_DIR / "agents.db"

_lock = threading.RLock()

_SCHEMA = """
CREATE TABLE IF NOT EXISTS agent_params (
  agent TEXT NOT NULL, param TEXT NOT NULL, value REAL NOT NULL,
  updated_at INTEGER, PRIMARY KEY (agent, param)
);
CREATE TABLE IF NOT EXISTS evolution_log (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  ts INTEGER, agent TEXT, action TEXT, detail TEXT,
  old_snapshot TEXT, new_snapshot TEXT
);
CREATE TABLE IF NOT EXISTS cases (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  ts INTEGER, agent TEXT, address TEXT, feature TEXT,
  label TEXT, outcome REAL
);
CREATE TABLE IF NOT EXISTS decisions (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  ts INTEGER, address TEXT, symbol TEXT, decision TEXT,
  confidence REAL, priority TEXT, price REAL, reason TEXT,
  reports TEXT, auto_trade INTEGER
);
"""


def _conn() -> sqlite3.Connection:
    con = sqlite3.connect(DB_PATH, check_same_thread=False)
    con.row_factory = sqlite3.Row
    return con


def init_db() -> None:
    with _lock, _conn() as con:
        con.executescript(_SCHEMA)


def now_ms() -> int:
    return int(time.time() * 1000)


# ---------------- Agent 参数 ----------------
def get_params(agent: str, defaults: Dict[str, float]) -> Dict[str, float]:
    with _lock, _conn() as con:
        rows = con.execute("SELECT param, value FROM agent_params WHERE agent=?", (agent,)).fetchall()
    params = dict(defaults)
    for r in rows:
        params[r["param"]] = r["value"]
    return params


def set_params(agent: str, params: Dict[str, float]) -> None:
    with _lock, _conn() as con:
        for k, v in params.items():
            con.execute(
                "INSERT INTO agent_params(agent,param,value,updated_at) VALUES(?,?,?,?) "
                "ON CONFLICT(agent,param) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at",
                (agent, k, float(v), now_ms()),
            )


# ---------------- 进化日志 ----------------
def log_evolution(agent: str, action: str, detail: str,
                  old_snapshot: Dict[str, float], new_snapshot: Dict[str, float]) -> int:
    with _lock, _conn() as con:
        cur = con.execute(
            "INSERT INTO evolution_log(ts,agent,action,detail,old_snapshot,new_snapshot) VALUES(?,?,?,?,?,?)",
            (now_ms(), agent, action, detail,
             json.dumps(old_snapshot, ensure_ascii=False),
             json.dumps(new_snapshot, ensure_ascii=False)),
        )
        return cur.lastrowid


def list_evolution(agent: Optional[str] = None, limit: int = 100) -> List[Dict[str, Any]]:
    with _lock, _conn() as con:
        if agent:
            rows = con.execute("SELECT * FROM evolution_log WHERE agent=? ORDER BY id DESC LIMIT ?", (agent, limit)).fetchall()
        else:
            rows = con.execute("SELECT * FROM evolution_log ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
    return [dict(r) for r in rows]


def rollback(entry_id: int) -> Dict[str, Any]:
    """回滚某条进化记录：将参数恢复为该条记录的快照 old_snapshot"""
    with _lock, _conn() as con:
        row = con.execute("SELECT agent, old_snapshot FROM evolution_log WHERE id=?", (entry_id,)).fetchone()
        if not row:
            raise ValueError(f"evolution entry #{entry_id} not found")
        snapshot = json.loads(row["old_snapshot"])
        for k, v in snapshot.items():
            con.execute(
                "INSERT INTO agent_params(agent,param,value,updated_at) VALUES(?,?,?,?) "
                "ON CONFLICT(agent,param) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at",
                (row["agent"], k, float(v), now_ms()),
            )
    return {"rolled_back": entry_id, "agent": row["agent"], "params": snapshot}


# ---------------- 案例 ----------------
def add_case(agent: str, address: str, feature: str, label: str, outcome: float = 0.0) -> None:
    with _lock, _conn() as con:
        con.execute("INSERT INTO cases(ts,agent,address,feature,label,outcome) VALUES(?,?,?,?,?,?)",
                    (now_ms(), agent, address, feature, label, outcome))


def list_cases(agent: Optional[str] = None, limit: int = 200) -> List[Dict[str, Any]]:
    with _lock, _conn() as con:
        if agent:
            rows = con.execute("SELECT * FROM cases WHERE agent=? ORDER BY id DESC LIMIT ?", (agent, limit)).fetchall()
        else:
            rows = con.execute("SELECT * FROM cases ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
    return [dict(r) for r in rows]


# ---------------- 决策 ----------------
def save_decision(address: str, symbol: str, decision: str, confidence: float, priority: str,
                  price: float, reason: str, reports: Dict[str, Any], auto_trade: bool) -> int:
    with _lock, _conn() as con:
        cur = con.execute(
            "INSERT INTO decisions(ts,address,symbol,decision,confidence,priority,price,reason,reports,auto_trade) "
            "VALUES(?,?,?,?,?,?,?,?,?,?)",
            (now_ms(), address, symbol, decision, confidence, priority, price, reason,
             json.dumps(reports, ensure_ascii=False), int(auto_trade)),
        )
        return cur.lastrowid


def list_decisions(limit: int = 100) -> List[Dict[str, Any]]:
    with _lock, _conn() as con:
        rows = con.execute("SELECT * FROM decisions ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
    return [dict(r) for r in rows]