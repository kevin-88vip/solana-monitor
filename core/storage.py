# -*- coding: utf-8 -*-
"""
持久化存储模块（SQLite，零依赖）
=================================
职责：
- 用户手动添加的币种（仅 Solana 合约地址）→ 持久化，重启不丢失
- 每个币种的历史行情快照（用于量比计算 / 趋势判断）
- BTC 大盘基线状态（用于 5% 异常检测）
- 推送记录（避免重复推送）
- 自动检索结果缓存（避免频繁搜索）
"""
from __future__ import annotations

import json
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

from config.settings import get_settings, ROOT_DIR

# 单进程内共享一个连接池（Streamlit 每个会话线程可安全使用，写操作加锁）
_lock = threading.Lock()


def _connect(db_path: Optional[str] = None) -> sqlite3.Connection:
    path = db_path or get_settings().db_path
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, timeout=30, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA busy_timeout=30000;")
    return conn


def init_db(db_path: Optional[str] = None) -> None:
    """建表（幂等）。"""
    conn = _connect(db_path)
    try:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS tokens (
                address        TEXT PRIMARY KEY,
                symbol         TEXT DEFAULT '',
                name           TEXT DEFAULT '',
                added_at       REAL NOT NULL,
                active         INTEGER DEFAULT 1,
                last_research_at REAL DEFAULT 0,
                meta           TEXT DEFAULT '{}'
            );

            CREATE TABLE IF NOT EXISTS snapshots (
                id         INTEGER PRIMARY KEY AUTOINCREMENT,
                address    TEXT NOT NULL,
                ts         REAL NOT NULL,
                data       TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_snapshots_addr_ts ON snapshots(address, ts);

            CREATE TABLE IF NOT EXISTS btc_state (
                id             INTEGER PRIMARY KEY CHECK (id = 1),
                baseline_price REAL,
                baseline_ts    REAL,
                last_price     REAL,
                last_ts        REAL,
                last_alert_kind TEXT DEFAULT '',
                last_alert_ts  REAL DEFAULT 0
            );

            CREATE TABLE IF NOT EXISTS alerts (
                id       INTEGER PRIMARY KEY AUTOINCREMENT,
                ts       REAL NOT NULL,
                kind     TEXT NOT NULL,
                address  TEXT DEFAULT '',
                title    TEXT DEFAULT '',
                content  TEXT DEFAULT '',
                sent     INTEGER DEFAULT 0
            );

            CREATE TABLE IF NOT EXISTS research_cache (
                address TEXT NOT NULL,
                kind    TEXT NOT NULL,
                ts      REAL NOT NULL,
                data    TEXT NOT NULL,
                PRIMARY KEY (address, kind)
            );

            CREATE TABLE IF NOT EXISTS kv_store (
                key   TEXT PRIMARY KEY,
                value TEXT NOT NULL
            );
            """
        )
        conn.commit()
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# 币种管理
# ---------------------------------------------------------------------------
def add_token(address: str, symbol: str = "", name: str = "", meta: Optional[Dict] = None) -> bool:
    """添加币种。已存在时更新元信息，返回是否新增。"""
    address = address.strip()
    if not address:
        return False
    init_db()
    conn = _connect()
    try:
        existing = conn.execute(
            "SELECT 1 FROM tokens WHERE address = ?", (address,)
        ).fetchone()
        with _lock:
            if existing:
                conn.execute(
                    "UPDATE tokens SET symbol=?, name=?, active=1, meta=? WHERE address=?",
                    (symbol, name, json.dumps(meta or {}, ensure_ascii=False), address),
                )
            else:
                conn.execute(
                    "INSERT INTO tokens(address, symbol, name, added_at, active, meta) VALUES (?,?,?,?,1,?)",
                    (address, symbol, name, time.time(), json.dumps(meta or {}, ensure_ascii=False)),
                )
            conn.commit()
        return not existing
    finally:
        conn.close()


def list_tokens(include_inactive: bool = False) -> List[Dict[str, Any]]:
    init_db()
    conn = _connect()
    try:
        sql = "SELECT * FROM tokens"
        if not include_inactive:
            sql += " WHERE active = 1"
        sql += " ORDER BY added_at ASC"
        rows = conn.execute(sql).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            try:
                d["meta"] = json.loads(d.get("meta") or "{}")
            except json.JSONDecodeError:
                d["meta"] = {}
            out.append(d)
        return out
    finally:
        conn.close()


def remove_token(address: str) -> None:
    """移除币种（软删除：active=0，历史记录与快照保留）。"""
    init_db()
    conn = _connect()
    try:
        with _lock:
            conn.execute("UPDATE tokens SET active=0 WHERE address = ?", (address,))
            conn.commit()
    finally:
        conn.close()


def get_token(address: str) -> Optional[Dict[str, Any]]:
    init_db()
    conn = _connect()
    try:
        r = conn.execute("SELECT * FROM tokens WHERE address = ?", (address,)).fetchone()
        if not r:
            return None
        d = dict(r)
        try:
            d["meta"] = json.loads(d.get("meta") or "{}")
        except json.JSONDecodeError:
            d["meta"] = {}
        return d
    finally:
        conn.close()


def touch_research(address: str, ts: float | None = None) -> None:
    init_db()
    conn = _connect()
    try:
        with _lock:
            conn.execute("UPDATE tokens SET last_research_at=? WHERE address=?", (ts or time.time(), address))
            conn.commit()
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# 行情快照
# ---------------------------------------------------------------------------
def save_snapshot(address: str, data: Dict[str, Any]) -> None:
    init_db()
    conn = _connect()
    try:
        with _lock:
            conn.execute(
                "INSERT INTO snapshots(address, ts, data) VALUES (?,?,?)",
                (address, time.time(), json.dumps(data, ensure_ascii=False, default=str)),
            )
            # 每个币种最多保留最近 300 条快照（约 5 小时 @ 60s 刷新）
            conn.execute(
                "DELETE FROM snapshots WHERE id NOT IN ("
                " SELECT id FROM snapshots WHERE address=? ORDER BY id DESC LIMIT 300"
                ") AND address=?",
                (address, address),
            )
            conn.commit()
    finally:
        conn.close()


def latest_snapshot(address: str) -> Optional[Dict[str, Any]]:
    init_db()
    conn = _connect()
    try:
        r = conn.execute(
            "SELECT data FROM snapshots WHERE address=? ORDER BY id DESC LIMIT 1", (address,)
        ).fetchone()
        if not r:
            return None
        return json.loads(r["data"])
    finally:
        conn.close()


def snapshot_history(address: str, limit: int = 100) -> List[Dict[str, Any]]:
    """按时间升序返回最近 N 条快照（用于趋势/量能基线）。"""
    init_db()
    conn = _connect()
    try:
        rows = conn.execute(
            "SELECT ts, data FROM snapshots WHERE address=? ORDER BY id DESC LIMIT ?",
            (address, limit),
        ).fetchall()
        out = []
        for r in reversed(rows):
            item = json.loads(r["data"])
            item["_ts"] = r["ts"]
            out.append(item)
        return out
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# BTC 大盘状态
# ---------------------------------------------------------------------------
def get_btc_state() -> Dict[str, Any]:
    init_db()
    conn = _connect()
    try:
        r = conn.execute("SELECT * FROM btc_state WHERE id=1").fetchone()
        return dict(r) if r else {}
    finally:
        conn.close()


def save_btc_state(state: Dict[str, Any]) -> None:
    init_db()
    conn = _connect()
    try:
        with _lock:
            conn.execute(
                """INSERT INTO btc_state(id, baseline_price, baseline_ts, last_price, last_ts, last_alert_kind, last_alert_ts)
                   VALUES (1, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT(id) DO UPDATE SET
                     baseline_price=excluded.baseline_price,
                     baseline_ts=excluded.baseline_ts,
                     last_price=excluded.last_price,
                     last_ts=excluded.last_ts,
                     last_alert_kind=excluded.last_alert_kind,
                     last_alert_ts=excluded.last_alert_ts""",
                (
                    state.get("baseline_price"),
                    state.get("baseline_ts", 0),
                    state.get("last_price"),
                    state.get("last_ts", 0),
                    state.get("last_alert_kind", ""),
                    state.get("last_alert_ts", 0),
                ),
            )
            conn.commit()
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# 推送记录
# ---------------------------------------------------------------------------
def save_alert(kind: str, title: str, content: str, address: str = "", sent: int = 1) -> None:
    init_db()
    conn = _connect()
    try:
        with _lock:
            conn.execute(
                "INSERT INTO alerts(ts, kind, address, title, content, sent) VALUES (?,?,?,?,?,?)",
                (time.time(), kind, address, title, content, sent),
            )
            conn.commit()
    finally:
        conn.close()


def latest_alert_ts(kind: str, address: str = "") -> float:
    init_db()
    conn = _connect()
    try:
        r = conn.execute(
            "SELECT ts FROM alerts WHERE kind=? AND address=? ORDER BY id DESC LIMIT 1",
            (kind, address),
        ).fetchone()
        return r["ts"] if r else 0.0
    finally:
        conn.close()


def list_alerts(limit: int = 30) -> List[Dict[str, Any]]:
    init_db()
    conn = _connect()
    try:
        rows = conn.execute("SELECT * FROM alerts ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# 自动检索缓存
# ---------------------------------------------------------------------------
def get_research_cache(address: str, kind: str) -> Optional[Dict[str, Any]]:
    init_db()
    conn = _connect()
    try:
        r = conn.execute(
            "SELECT ts, data FROM research_cache WHERE address=? AND kind=?",
            (address, kind),
        ).fetchone()
        if not r:
            return None
        return {"ts": r["ts"], "data": json.loads(r["data"])}
    finally:
        conn.close()


def save_research_cache(address: str, kind: str, data: Any) -> None:
    init_db()
    conn = _connect()
    try:
        with _lock:
            conn.execute(
                """INSERT INTO research_cache(address, kind, ts, data) VALUES (?,?,?,?)
                   ON CONFLICT(address, kind) DO UPDATE SET ts=excluded.ts, data=excluded.data""",
                (address, kind, time.time(), json.dumps(data, ensure_ascii=False, default=str)),
            )
            conn.commit()
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# KV 工具（界面设置持久化，如前台开关 Telegram）
# ---------------------------------------------------------------------------
def kv_set(key: str, value: str) -> None:
    init_db()
    conn = _connect()
    try:
        with _lock:
            conn.execute(
                "INSERT INTO kv_store(key, value) VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (key, value),
            )
            conn.commit()
    finally:
        conn.close()


def kv_get(key: str, default: str = "") -> str:
    init_db()
    conn = _connect()
    try:
        r = conn.execute("SELECT value FROM kv_store WHERE key=?", (key,)).fetchone()
        return r["value"] if r else default
    finally:
        conn.close()