# -*- coding: utf-8 -*-
"""
全局配置模块
============
所有可调参数都通过环境变量 / .env 文件注入，并带默认值。
Telegram 默认值按需求写入：TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID。
本模块同时承担「开关/关闭推送」「修改刷新频率」等运行时配置的职责。
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List

from dotenv import load_dotenv

# 项目根目录（本文件位于 <root>/config/）
ROOT_DIR = Path(__file__).resolve().parent.parent
# 加载 .env（若存在）；不存在时静默跳过，使用默认值
load_dotenv(ROOT_DIR / ".env")

# ---------------------------------------------------------------------------
# Streamlit Cloud 兼容：将 st.secrets 顶层字符串键合并进环境变量
# （Streamlit secrets 不会自动写入 os.environ；此处统一成环境变量读取方式）
# ---------------------------------------------------------------------------
try:
    import streamlit as st  # type: ignore

    if hasattr(st, "secrets"):
        for _k, _v in st.secrets.items():
            if isinstance(_v, str) and not os.getenv(_k):
                os.environ[_k] = _v
except Exception:  # pragma: no cover - 非 Streamlit 环境静默跳过
    pass

# ---------------------------------------------------------------------------
# Telegram 默认配置（需求指定值）
# ---------------------------------------------------------------------------
DEFAULT_TELEGRAM_BOT_TOKEN = "9256274366:AAEit6VWiHAVMSnpb_HLBSzP1G6690McHHg"
DEFAULT_TELEGRAM_CHAT_ID = "2058313485"


@dataclass
class Settings:
    """平台运行时配置（全部可被环境变量覆盖）。"""

    # ---- 数据源 ----
    solana_rpc_url: str = field(
        default_factory=lambda: os.getenv("SOLANA_RPC_URL", "https://api.mainnet-beta.solana.com")
    )
    birdeye_api_key: str = field(default_factory=lambda: os.getenv("BIRDEYE_API_KEY", ""))
    birdeye_api_url: str = field(
        default_factory=lambda: os.getenv("BIRDEYE_API_URL", "https://public-api.birdeye.so")
    )

    # ---- LLM（OpenAI 兼容 /chat/completions，可选。未配置时自动降级为规则引擎） ----
    llm_api_key: str = field(default_factory=lambda: os.getenv("LLM_API_KEY", ""))
    llm_base_url: str = field(
        default_factory=lambda: os.getenv("LLM_BASE_URL", "https://api.openai.com/v1")
    )
    llm_model: str = field(
        default_factory=lambda: os.getenv("LLM_MODEL", "gpt-4o-mini")
    )
    llm_timeout: int = field(default_factory=lambda: int(os.getenv("LLM_TIMEOUT", "60")))

    # ---- Telegram（需求默认值已写入；可在 .env 中覆盖） ----
    telegram_bot_token: str = field(
        default_factory=lambda: os.getenv("TELEGRAM_BOT_TOKEN", DEFAULT_TELEGRAM_BOT_TOKEN)
    )
    telegram_chat_id: str = field(
        default_factory=lambda: os.getenv("TELEGRAM_CHAT_ID", DEFAULT_TELEGRAM_CHAT_ID)
    )
    telegram_enabled: bool = field(
        default_factory=lambda: os.getenv("TELEGRAM_ENABLED", "true").lower() in ("1", "true", "yes")
    )
    # 按推送场景的开关
    push_enabled: Dict[str, bool] = field(default_factory=lambda: {
        "buy": _env_bool("PUSH_BUY", True),            # 新买入建议
        "sell": _env_bool("PUSH_SELL", True),          # 卖出/止盈建议
        "stop": _env_bool("PUSH_STOP", True),          # 止损建议
        "market": _env_bool("PUSH_MARKET", True),      # 大盘异常（BTC 涨跌超阈值）
        "policy": _env_bool("PUSH_POLICY", True),      # 重大政策/监管消息
        "volume": _env_bool("PUSH_VOLUME", True),      # 量能异常放大
        "symmetry": _env_bool("PUSH_SYMMETRY", True),  # 对称结构形成
    })
    # 同类告警冷却时间（分钟），避免重复轰炸
    alert_cooldown_minutes: int = field(
        default_factory=lambda: int(os.getenv("ALERT_COOLDOWN_MINUTES", "15"))
    )

    # ---- 大盘监控 ----
    btc_threshold_pct: float = field(
        default_factory=lambda: float(os.getenv("BTC_THRESHOLD_PCT", "5.0"))
    )
    news_query: str = field(
        default_factory=lambda: os.getenv(
            "NEWS_QUERY",
            '(crypto OR bitcoin OR solana) AND (regulation OR SEC OR ETF OR policy OR ban OR congress OR lawsuit OR CPI OR rate)'
        )
    )
    policy_keywords: List[str] = field(default_factory=lambda: [
        "regulat", "sec ", "sec,", " etf", "ban", "policy", "congress", "lawsuit",
        "sue", "fined", "cpi", "rate cut", "fed", "treasury", "stablecoin bill",
        "监管", "政策", "禁令", "诉讼", "利空", "利好", "美联储", "加息", "降息",
    ])

    # ---- 数据库 / 缓存 ----
    db_path: str = field(
        default_factory=lambda: os.getenv("DB_PATH", str(ROOT_DIR / "data" / "solana_monitor.db"))
    )
    research_cache_ttl_hours: int = field(
        default_factory=lambda: int(os.getenv("RESEARCH_CACHE_TTL_HOURS", "6"))
    )

    # ---- 界面 ----
    default_refresh_seconds: int = field(
        default_factory=lambda: int(os.getenv("DEFAULT_REFRESH_SECONDS", "60"))
    )


def _env_bool(name: str, default: bool) -> bool:
    v = os.getenv(name)
    if v is None:
        return default
    return v.lower() in ("1", "true", "yes")


# 全局单例（懒加载）
_settings: Settings | None = None


def get_settings() -> Settings:
    global _settings
    if _settings is None:
        _settings = Settings()
    return _settings


def reload_settings() -> Settings:
    """重新从环境变量加载（界面修改配置后调用）。"""
    global _settings
    _settings = Settings()
    return _settings