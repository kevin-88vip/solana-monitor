# -*- coding: utf-8 -*-
"""
pytest 全局配置：确保测试使用独立的数据库文件，不污染真实数据。
conftest 在测试模块导入前执行，保证 config.settings 读取到正确的 DB_PATH。
"""
from __future__ import annotations

import glob
import os

_TEST_DB = "/tmp/solana_monitor_test.db"

# 必须在任何 storage/get_settings 调用前设置
os.environ["DB_PATH"] = _TEST_DB

# 清掉历史测试库
for f in glob.glob(_TEST_DB + "*"):
    try:
        os.remove(f)
    except OSError:
        pass

# 禁止测试期间意外发送真实 Telegram
os.environ.setdefault("TELEGRAM_ENABLED", "false")