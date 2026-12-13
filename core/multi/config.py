# -*- coding: utf-8 -*-
"""多智能体后端 · 全局配置（环境变量注入，可被 .env 覆盖）"""
from __future__ import annotations

import os
from pathlib import Path

from dotenv import load_dotenv

ROOT_DIR = Path(__file__).resolve().parent.parent.parent  # solana-platform/
SERVER_DIR = Path(__file__).resolve().parent
load_dotenv(ROOT_DIR / ".env")

# Streamlit Cloud 兼容：将 st.secrets 顶层字符串键合并进环境变量
try:
    import streamlit as st  # type: ignore
    if hasattr(st, "secrets"):
        for _k, _v in st.secrets.items():
            if isinstance(_v, str) and not os.getenv(_k):
                os.environ[_k] = _v
except Exception:  # 非 Streamlit 环境静默跳过
    pass


class Settings:
    # ---- 服务 ----
    HOST: str = os.getenv("HOST", "0.0.0.0")
    PORT: int = int(os.getenv("PORT", "8000"))

    # ---- 数据源 ----
    # DexScreener 公开 API（免费，无需 key）
    DEXSCREENER_API: str = os.getenv("DEXSCREENER_API", "https://api.dexscreener.com/latest/dex/tokens/{address}")
    # Solana 公共 RPC（免费，建议替换为自己的 Helius/QuickNode key）
    SOLANA_RPC: str = os.getenv("SOLANA_RPC", "https://api.mainnet-beta.solana.com")
    # Birdeye（可选，增强安全/持币数据；未配置时相关维度返回“需要 API Key”）
    BIRDEYE_API_KEY: str = os.getenv("BIRDEYE_API_KEY", "")
    BIRDEYE_API: str = os.getenv("BIRDEYE_API", "https://public-api.birdeye.so")
    # GMGN（可选补充，限流时自动降级）
    GMGN_API: str = os.getenv("GMGN_API", "")
    # GeckoTerminal 公开 API（免费 no-key，真实 K 线 OHLC）
    GECKOTERMINAL_API: str = os.getenv("GECKOTERMINAL_API", "https://api.geckoterminal.com/api/v2")

    # ---- LLM 研判（可选）----
    # 有 COZE_INTEGRATION_MODEL_BASE_URL + COZE_WORKLOAD_IDENTITY_API_KEY 时启用 LLM 大脑
    # 否则使用确定性规则评分兜底（真实计算，非伪造）
    LLM_BASE_URL: str = os.getenv("COZE_INTEGRATION_MODEL_BASE_URL", "")
    LLM_API_KEY: str = os.getenv("COZE_WORKLOAD_IDENTITY_API_KEY", "")
    LLM_MODEL: str = os.getenv("LLM_MODEL", "doubao-seed-2-0-lite-260215")
    LLM_TIMEOUT: int = int(os.getenv("LLM_TIMEOUT", "60"))

    # ---- Telegram（凭据只从环境变量 / .env / st.secrets 注入，代码不硬编码）----
    TELEGRAM_BOT_TOKEN: str = os.getenv("TELEGRAM_BOT_TOKEN", "")
    TELEGRAM_CHAT_ID: str = os.getenv("TELEGRAM_CHAT_ID", "")
    TG_ENABLED: bool = os.getenv("TG_ENABLED", "true").lower() == "true"

    # ---- 风控 ----
    AUTO_TRADE: bool = os.getenv("AUTO_TRADE", "true").lower() == "true"
    # 大脑总分低于该阈值时自动暂停自动交易（仅监控/建议）
    SAFE_THRESHOLD: float = float(os.getenv("SAFE_THRESHOLD", "60"))

    # ---- 进化 ----
    # 每个角色的进化频率（N 笔分析后触发一次）
    EVOLVE_EVERY: int = int(os.getenv("EVOLVE_EVERY", "20"))
    MARKET_REBOOT_EVERY: int = int(os.getenv("MARKET_REBOOT_EVERY", "120"))  # 市场状态检测频率（分钟）


settings = Settings()