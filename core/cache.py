# -*- coding: utf-8 -*-
"""
进程内 TTL 缓存
===============
用于对外数据源做「跨刷新窗口的短期缓存」（如行情 45s、新闻 5min），
显著减少 Streamlit 自动刷新时的重复外呼，从而大幅降低刷新耗时。

- 线程安全（加锁），兼容 engine 并发拉取
- 返回 deepcopy，避免调用方修改污染缓存
"""
from __future__ import annotations

import copy
import functools
import threading
import time
from typing import Any, Callable, Dict, Tuple

_CACHE: Dict[Tuple[Any, ...], Tuple[float, Any]] = {}
_LOCK = threading.Lock()


def ttl_cache(ttl: float = 60.0) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
    """装饰器：为纯函数添加进程内 TTL 缓存（单位秒）。"""

    def deco(fn: Callable[..., Any]) -> Callable[..., Any]:
        @functools.wraps(fn)
        def wrapper(*args: Any, **kwargs: Any) -> Any:
            key = (fn.__name__, args, tuple(sorted(kwargs.items())))
            now = time.time()
            with _LOCK:
                hit = _CACHE.get(key)
                if hit is not None and now - hit[0] < ttl:
                    try:
                        return copy.deepcopy(hit[1])
                    except Exception:  # noqa: BLE001 - deepcopy 失败则原样返回
                        return hit[1]
            val = fn(*args, **kwargs)
            with _LOCK:
                _CACHE[key] = (now, val)
            try:
                return copy.deepcopy(val)
            except Exception:  # noqa: BLE001
                return val

        return wrapper

    return deco


def cache_clear() -> None:
    """清空全部缓存（测试/调试用）。"""
    with _LOCK:
        _CACHE.clear()


def cache_stats() -> int:
    with _LOCK:
        return len(_CACHE)