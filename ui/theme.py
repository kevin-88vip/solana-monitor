# -*- coding: utf-8 -*-
"""
深色科技金融主题（v2 · 炫酷版）
================================
深色背景 + 霓虹光晕 + 渐变卡片 + 发光动画，适合长时间盯盘的专业质感。
所有 class 与 v1 完全兼容（panel / kpi / alert-banner / action-badge 等）。
"""
from __future__ import annotations


def inject_css() -> None:
    import streamlit as st

    st.markdown(
        """
<style>
:root {
  --bg: #070b14;
  --bg-2: #0c1424;
  --panel: rgba(19, 32, 54, 0.72);
  --panel-2: rgba(26, 40, 66, 0.66);
  --border: #233350;
  --text: #e8eefb;
  --text-dim: #7e8db0;
  --accent: #22d3ee;
  --accent-2: #38bdf8;
  --green: #34d399;
  --red: #fb7185;
  --amber: #fbbf24;
  --violet: #a78bfa;
}

/* ===== 全局背景：深色 + 顶部霓虹光晕 ===== */
html, body, .stApp {
  background:
    radial-gradient(1200px 500px at 85% -100px, rgba(34,211,238,.13), transparent 60%),
    radial-gradient(900px 420px at -80px 0px, rgba(167,139,250,.10), transparent 60%),
    linear-gradient(180deg, #070b14 0%, #0a1120 40%, #070b14 100%);
  color: var(--text);
  font-family: 'Inter', 'PingFang SC', 'Microsoft YaHei', -apple-system, sans-serif;
}
.stApp [data-testid="stHeader"] { background: transparent; }
.block-container { padding-top: 1.2rem; padding-bottom: 3rem; }

/* ===== 滚动条 ===== */
::-webkit-scrollbar { width: 8px; height: 8px; }
::-webkit-scrollbar-thumb { background: #1d2b47; border-radius: 8px; }
::-webkit-scrollbar-thumb:hover { background: #2c4170; }
::-webkit-scrollbar-track { background: transparent; }

/* ===== 标题：霓虹渐变 ===== */
h1, h2, h3, h4 { color: var(--text); letter-spacing: .4px; }
h1 {
  background: linear-gradient(90deg, #e8eefb 0%, #22d3ee 55%, #a78bfa 100%);
  -webkit-background-clip: text; background-clip: text; -webkit-text-fill-color: transparent;
  filter: drop-shadow(0 0 14px rgba(34,211,238,.25));
}
.section-title {
  font-size: .82rem; font-weight: 700; color: var(--accent);
  text-transform: uppercase; letter-spacing: 1.4px;
  margin-bottom: .55rem;
  text-shadow: 0 0 12px rgba(34,211,238,.45);
}

/* ===== 段落分隔线 ===== */
hr { border-color: rgba(35,51,80,.55) !important; }

/* ===== 侧边栏 ===== */
[data-testid="stSidebar"] {
  background: linear-gradient(180deg, rgba(12,20,36,.96), rgba(7,11,20,.98));
  border-right: 1px solid var(--border);
}
[data-testid="stSidebar"] > div:first-child { padding-top: .8rem; }

/* ===== 卡片：发光渐变 + hover 上浮 ===== */
.panel {
  background: linear-gradient(160deg, rgba(23,38,64,.82) 0%, rgba(10,17,32,.85) 100%);
  border: 1px solid var(--border);
  border-radius: 16px;
  padding: 1rem 1.15rem;
  margin-bottom: .9rem;
  box-shadow: 0 6px 24px rgba(2,6,23,.55), inset 0 1px 0 rgba(148,163,184,.06);
  backdrop-filter: blur(4px);
  transition: transform .18s ease, box-shadow .18s ease, border-color .18s ease;
}
.panel:hover { transform: translateY(-2px); border-color: rgba(34,211,238,.4); box-shadow: 0 10px 30px rgba(2,6,23,.65), 0 0 22px rgba(34,211,238,.10); }
.panel.highlight {
  border-color: rgba(34,211,238,.55);
  box-shadow: 0 0 26px rgba(34,211,238,.14), inset 0 1px 0 rgba(148,163,184,.07);
}

/* ===== KPI：渐变 + hover 发光 ===== */
.kpi-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(135px, 1fr)); gap: 10px; }
.kpi {
  background: linear-gradient(160deg, rgba(26,40,66,.85), rgba(16,24,40,.9));
  border: 1px solid var(--border);
  border-radius: 14px;
  padding: .65rem .85rem;
  box-shadow: inset 0 1px 0 rgba(148,163,184,.05);
  transition: all .18s ease;
}
.kpi:hover { border-color: rgba(34,211,238,.5); box-shadow: 0 0 16px rgba(34,211,238,.14); transform: translateY(-1px); }
.kpi .k-label { font-size: .7rem; color: var(--text-dim); letter-spacing: .4px; }
.kpi .k-value { font-size: 1.08rem; font-weight: 800; color: var(--text); margin-top: 3px; font-variant-numeric: tabular-nums; }
.kpi .k-sub { font-size: .7rem; margin-top: 3px; }

.up { color: var(--green) !important; text-shadow: 0 0 10px rgba(52,211,153,.35); }
.down { color: var(--red) !important; text-shadow: 0 0 10px rgba(251,113,133,.3); }
.dim { color: var(--text-dim) !important; }
.accent { color: var(--accent) !important; text-shadow: 0 0 12px rgba(34,211,238,.4); }
.amber { color: var(--amber) !important; }

/* ===== 告警横幅：渐变 + 呼吸动画 ===== */
.alert-banner {
  border-radius: 14px;
  padding: .85rem 1.05rem;
  margin-bottom: .9rem;
  font-weight: 600;
  font-size: .95rem;
  border: 1px solid;
  backdrop-filter: blur(4px);
  animation: bannerPulse 2.6s ease-in-out infinite;
}
@keyframes bannerPulse {
  0%, 100% { box-shadow: 0 0 0 0 rgba(255,255,255,0); }
  50% { box-shadow: 0 0 18px 0 rgba(255,255,255,.05); }
}
.alert-banner.red { background: linear-gradient(90deg, rgba(251,113,133,.14), rgba(251,113,133,.05)); border-color: rgba(251,113,133,.55); color: #fda4af; }
.alert-banner.amber { background: linear-gradient(90deg, rgba(251,191,36,.12), rgba(251,191,36,.04)); border-color: rgba(251,191,36,.5); color: #fde68a; }
.alert-banner.green { background: linear-gradient(90deg, rgba(52,211,153,.1), rgba(52,211,153,.03)); border-color: rgba(52,211,153,.5); color: #a7f3d0; }
.alert-banner .tag { font-size: .75rem; background: rgba(255,255,255,.09); padding: 2px 9px; border-radius: 6px; margin-right: 9px; }

/* ===== 建议卡动作徽标：发光 ===== */
.action-badge { display:inline-block; padding: 4px 12px; border-radius: 9px; font-size: .86rem; font-weight: 800; letter-spacing:.4px; }
.action-buy { background: rgba(52,211,153,.16); color: var(--green); border:1px solid rgba(52,211,153,.45); box-shadow: 0 0 14px rgba(52,211,153,.22);}
.action-watch { background: rgba(56,189,248,.14); color: var(--accent-2); border:1px solid rgba(56,189,248,.4); box-shadow: 0 0 14px rgba(56,189,248,.2);}
.action-sell { background: rgba(251,191,36,.14); color: var(--amber); border:1px solid rgba(251,191,36,.4); box-shadow: 0 0 14px rgba(251,191,36,.2);}
.action-stop { background: rgba(251,113,133,.16); color: var(--red); border:1px solid rgba(251,113,133,.45); box-shadow: 0 0 14px rgba(251,113,133,.22);}

/* ===== 建议点位 ===== */
.lv-grid { display:grid; grid-template-columns: repeat(3, 1fr); gap:8px; margin: .6rem 0; }
.lv { background: linear-gradient(160deg, rgba(12,20,36,.9), rgba(16,24,40,.9)); border:1px solid var(--border); border-radius: 12px; padding:.55rem; text-align:center; transition: border-color .18s ease; }
.lv:hover { border-color: rgba(34,211,238,.4); }
.lv .lv-label { font-size:.68rem; color:var(--text-dim); letter-spacing:.3px; }
.lv .lv-val { font-size:.98rem; font-weight:800; font-variant-numeric: tabular-nums; }

/* ===== 表格 ===== */
div[data-testid="stDataFrame"] { border: 1px solid var(--border); border-radius: 12px; overflow: hidden; box-shadow: inset 0 1px 0 rgba(148,163,184,.04); }

/* ===== 通用 ===== */
.foot-note { font-size: .74rem; color: var(--text-dim); }
.tf-tabs button { font-size: .8rem; }
a { color: var(--accent-2); text-decoration: none; }
a:hover { text-decoration: underline; }

/* 状态指示灯（app.py 顶部状态条） */
.status-dot { display:inline-block; width:9px; height:9px; border-radius:50%; margin-right:6px; }
.status-ok { background: var(--green); box-shadow: 0 0 8px rgba(52,211,153,.8); animation: blink 1.6s infinite; }
.status-warn { background: var(--amber); box-shadow: 0 0 8px rgba(251,191,36,.8); }
@keyframes blink { 0%,100%{opacity:1;} 50%{opacity:.45;} }
.status-chip {
  display:inline-block; background: rgba(34,211,238,.08); border:1px solid rgba(34,211,238,.35);
  color:#67e8f9; border-radius:999px; padding:3px 12px; margin-right:8px; font-size:.78rem; font-weight:600;
}
.status-chip-neutral { background: rgba(148,163,184,.08); border:1px solid rgba(148,163,184,.3); color:#a5b4cf; }
</style>
""",
        unsafe_allow_html=True,
    )