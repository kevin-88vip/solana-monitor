"""全应用模式冒烟：四种界面（全息大屏 / 实时看板 / 多智能体控制台 / 收益面板）渲染不抛异常。"""
import os

from streamlit.testing.v1 import AppTest

MODES = ["🛰 全息大屏", "📊 实时数据看板", "🧠 多智能体控制台", "💸 收益面板"]
APP_PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "app.py")


def test_all_modes_render():
    for mode in MODES:
        at = AppTest.from_file(APP_PATH, default_timeout=90)
        at.run()
        radios = at.sidebar.radio
        assert len(radios) > 0, f"{mode}: sidebar radio 未渲染（异常: {at.exception}）"
        radios[0].set_value(mode)
        at.run()
        assert not at.exception, f"{mode}: 渲染异常 -> {[str(e.value) for e in at.exception]}"