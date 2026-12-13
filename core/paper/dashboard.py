"""真实数据大屏 —— 保留 index.html 全息球体视觉，注入真实数据驱动。

实现方式：
1. 读取用户上传的 solana_platform_dashboard.html（球体/雷达/布局原样保留）
2. 在 <head> 注入 setInterval 拦截器（停掉 tickData/runPipelineStep 等模拟循环，保留 requestAnimationFrame 球体动画）
3. 在 <body> 尾注入 window.__REAL_DATA__ + 应用脚本：用真实数据覆写 SIM 对象并重绘各模块
4. 无法接入真实数据源的模块（链上安全/钱包监控/KOL）如实标注「待接入」，绝不伪造

数据源：
- 账户/持仓/交易/决策/日志：Supabase（云端持久化）
- 实时价格：DexScreener（scanner.fetch_*）
- BTC/ETH/SOL 大盘：CoinGecko 免费公开接口（sparkline 7d）
"""
from __future__ import annotations

import json
import os
from datetime import datetime, timezone, timedelta
from typing import Any, Dict, List, Optional

import httpx
import streamlit as st

from core.paper.storage import PaperStorage
from core.paper.scanner import fetch_sol_price, fetch_token_price

BEIJING_TZ = timezone(timedelta(hours=8))

COINGECKO_MARKETS_URL = (
    "https://api.coingecko.com/api/v3/coins/markets"
    "?vs_currency=usd&ids=bitcoin,ethereum,solana"
    "&sparkline=true&price_change_percentage=24h"
)

DECISION_LABELS = ("buy", "hold", "observe", "avoid", "unknown")

HTML_PATH = os.path.join(
    os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
    "solana_platform_dashboard.html",
)

ROLE_NAMES = {
    "recon": "侦查扫描",
    "research": "市场调研",
    "chart": "图表分析",
    "brain": "中央指挥大脑",
}


def _now_bj() -> str:
    return datetime.now(BEIJING_TZ).strftime("%Y-%m-%d %H:%M:%S")


def _fmt_hm(value: Optional[str]) -> str:
    if not value:
        return "-"
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return dt.astimezone(BEIJING_TZ).strftime("%H:%M:%S")
    except Exception:
        return str(value)[11:19]


def fetch_market_summary() -> List[Dict[str, Any]]:
    """CoinGecko 真实大盘行情：BTC/ETH/SOL 当前价、24h 涨跌、7 日价格序列。

    失败返回空列表（界面显示行情暂不可用，绝不伪造）。
    """
    try:
        resp = httpx.get(COINGECKO_MARKETS_URL, timeout=8,
                         headers={"Accept": "application/json"})
        if resp.status_code != 200:
            return []
        data = resp.json()
        if not isinstance(data, list):
            return []
        out = []
        for c in data:
            spark = (c.get("sparkline_in_7d") or {}).get("price") or []
            out.append({
                "id": c.get("id") or "?",
                "symbol": (c.get("symbol") or "?").upper(),
                "name": c.get("name") or "?",
                "price_usd": float(c.get("current_price") or 0),
                "change_24h": float(c.get("price_change_percentage_24h") or 0),
                "spark": [float(x) for x in spark if isinstance(x, (int, float))],
            })
        return out
    except Exception:
        return []


def _decision_class(decision: str) -> str:
    d = (decision or "").strip().lower()
    for label in DECISION_LABELS:
        if d.startswith(label):
            return label
    return "unknown"


def build_dashboard_data() -> Dict[str, Any]:
    """一次性拉取大屏所需的全部真实数据（Supabase + 实时价 + 大盘）。"""
    storage = PaperStorage()
    account = storage.get_account()
    positions = storage.open_positions() or []
    trades = storage.recent_trades(30) or []
    decisions = storage.recent_decisions(40) or []
    logs = storage.recent_logs(50) or []
    sol_price = fetch_sol_price()
    market = fetch_market_summary()

    held_latest: Dict[str, Optional[float]] = {}
    for p in positions:
        held_latest[p.get("token_address") or ""] = fetch_token_price(p.get("token_address") or "")

    dist = {label: 0 for label in DECISION_LABELS}
    for d in decisions:
        dist[_decision_class(d.get("decision") or "")] += 1

    return {
        "account": account,
        "positions": positions,
        "trades": trades,
        "decisions": decisions,
        "logs": logs,
        "sol_price": sol_price,
        "held_latest": held_latest,
        "decision_dist": dist,
        "market": market,
        "fetched_at": _now_bj(),
    }


def build_realdata_payload(data: Dict[str, Any]) -> Dict[str, Any]:
    """把云端真实数据映射成 index.html 的 SIM 形状 payload。"""
    account = data["account"]
    positions = data["positions"]
    trades = data["trades"]
    decisions = data["decisions"]
    logs = data["logs"]
    sol = data["sol_price"]
    market = data["market"]
    held_latest = data["held_latest"]
    dist = data["decision_dist"]

    # ---- KPI（全部折算 SOL；无 SOL 价时退回 USD 并标注）----
    pnl = 0.0
    try:
        equity = float(account.get("equity_usd") or 0) if account else 0
        balance = float(account.get("balance_usd") or 0) if account else 0
        realized = float(account.get("realized_pnl_usd") or 0) if account else 0
        initial = float(account.get("initial_capital_usd") or 0) if account else 0
        pnl = realized + (equity - balance)
        pnl_pct = (pnl / initial * 100) if initial else 0.0
    except Exception:
        equity = balance = pnl = pnl_pct = 0.0

    held_usd = 0.0
    for p in positions:
        latest = held_latest.get(p.get("token_address") or "")
        if latest is not None:
            held_usd += float(p.get("quantity") or 0) * latest

    if sol and sol > 0:
        total_sol, cash_sol, held_sol, pnl_sol = equity / sol, balance / sol, held_usd / sol, pnl / sol
        sol_suffix = "SOL"
    else:
        total_sol, cash_sol, held_sol, pnl_sol = equity, balance, held_usd, pnl
        sol_suffix = "USD(SOL价暂缺)"

    # ---- 持仓（真实 positions + 实时价）----
    tokens = []
    for p in positions:
        sym = p.get("symbol") or (p.get("token_address") or "?")[:8]
        token_addr = p.get("token_address") or ""
        latest = held_latest.get(token_addr)
        try:
            entry = float(p.get("entry_price_usd") or 0)
            qty = float(p.get("quantity") or 0)
        except Exception:
            entry = qty = 0.0
        if latest and entry:
            pct = (latest - entry) / entry * 100
            tp = float(p.get("take_profit_price") or 0)
            sl = float(p.get("stop_loss_price") or 0)
            if tp and latest >= tp:
                advice = "止盈区"
            elif sl and latest <= sl:
                advice = "止损区"
            else:
                advice = "持有"
        else:
            pct = 0.0
            advice = "无实时价"
        tokens.append({"sym": sym, "pct": round(pct, 2), "advice": advice,
                       "price": latest if latest is not None else (entry or 0),
                       "qty": qty, "token": token_addr})

    # ---- 挂单（最近真实交易，按买入/卖出展示）----
    orders = []
    for t in trades[:8]:
        sym = t.get("symbol") or (t.get("token_address") or "?")[:8]
        side = str(t.get("side") or "buy")
        if side in ("buy", "买入"):
            side_cn, st = "买入", "已成交"
        elif side in ("sell", "卖出", "stop_loss", "take_profit"):
            side_cn, st = "卖出", "已成交"
        else:
            side_cn, st = side, "已成交"
        try:
            amt = float(t.get("amount_usd") or 0)
        except Exception:
            amt = 0.0
        qty_sol = f"${amt:,.2f}" if amt else (t.get("quantity") or "-")
        orders.append({"sym": sym, "side": side_cn, "qty": str(qty_sol), "st": st})

    # ---- 大盘（真实 + 7日序列）----
    markets = []
    for m in market:
        markets.append({
            "sym": m["symbol"],
            "name": m["name"],
            "pct": round(m["change_24h"], 2),
            "series": m.get("spark") or [],
        })

    # ---- 决策归档（真实 decisions）----
    archive = []
    for d in decisions[:40]:
        archive.append({
            "time": _fmt_hm(d.get("created_at")),
            "role": d.get("agent_params", {}).get("role") if isinstance(d.get("agent_params"), dict) else None,
            "type": "decision",
            "token": d.get("symbol") or (d.get("token_address") or "?")[:8],
            "conclusion": (f"{d.get('decision') or '?'} "
                           f"(信心{round(float(d.get('confidence') or 0), 2)}) "
                           f"理由: {d.get('reason') or '-'}"),
        })

    # ---- 雷达计数（真实决策分布）----
    radar = {
        "buy": dist.get("buy", 0),
        "warn": dist.get("unknown", 0),
        "watch": dist.get("hold", 0) + dist.get("observe", 0),
        "cold": dist.get("avoid", 0),
    }

    # ---- 执行/扫描日志（真实 paper_logs）----
    def to_log(ln: Dict[str, Any]) -> Dict[str, Any]:
        return {
            "time": _fmt_hm(ln.get("created_at")),
            "level": str(ln.get("level") or "INFO").upper(),
            "msg": str(ln.get("message") or ""),
            "module": str(ln.get("module") or ""),
        }

    exec_logs = [to_log(x) for x in logs]
    scan_logs = [to_log(x) for x in logs if str(x.get("module") or "") != "scanner"]

    # ---- TG 配置状态（真实）----
    tg_on = bool(os.getenv("TELEGRAM_BOT_TOKEN") and os.getenv("TELEGRAM_CHAT_ID"))
    tg = [
        {"name": "买入信号", "on": tg_on},
        {"name": "风险提醒", "on": tg_on},
        {"name": "止盈止损推送", "on": tg_on},
        {"name": "运行快照", "on": tg_on},
    ]
    tg_tip = ("Telegram 已配置：买卖/止盈止损/轮询快照会真实推送。" if tg_on
              else "Telegram 未配置：环境变量 TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID 缺失，通知已跳过。")

    return {
        "total": round(total_sol, 2),
        "cash": round(cash_sol, 2),
        "posValue": round(held_sol, 2),
        "pnl": round(pnl_sol, 2),
        "pnlPct": round(pnl_pct, 2),
        "count": len(positions),
        "solUnit": sol_suffix,
        "tokens": tokens,
        "orders": orders,
        "markets": markets,
        "archive": archive,
        "radar": radar,
        "execLogs": exec_logs,
        "scanLogs": scan_logs,
        "tg": tg,
        "tgTip": tg_tip,
        "pendingModules": ["intakeGrid", "activeMon", "otherMon", "kolList", "smartList", "histPos", "evoList"],
        "fetchedAt": data["fetched_at"],
    }


@st.cache_data(show_spinner=False)
def _read_dashboard_html() -> str:
    with open(HTML_PATH, "r", encoding="utf-8") as f:
        return f.read()


def _safe_json(payload: Dict[str, Any]) -> str:
    """序列化为可安全嵌入 <script> 的 JSON（转义 </ 防闭合注入）。"""
    return json.dumps(payload, ensure_ascii=False).replace("</", "<\\/").replace("\u2028", "\\u2028").replace("\u2029", "\\u2029")


_HEAD_INTERCEPT = """<script>
(function(){var _o=window.setInterval;window.__iv=[];window.setInterval=function(fn,ms){var id=_o(fn,ms);window.__iv.push(id);return id;};})();
</script>
"""


def _build_apply_script(payload_json: str) -> str:
    return """
<script>
(function(){
  /* 真实数据注入（运行时替换为 window.__REAL_DATA__ = {...};） */
  __REAL_DATA_PLACEHOLDER__
  var badge=document.querySelector('.badge-sim');
  var setBadge=function(txt,ok){ try{ if(badge){ badge.textContent=txt; badge.style.background=(ok?'#059669':'#b45309'); badge.style.color='#fff'; badge.style.padding='3px 10px'; badge.style.borderRadius='999px'; badge.style.fontSize='11px'; } }catch(e){} };
  try{
    var R = window.__REAL_DATA__ || {};
    var S = SIM;
    if(!S){ setBadge('真实数据 · 页面模板未就绪', false); console.error('[REAL-DASH] SIM not ready'); return; }
    /* 停掉所有模拟定时器（tickData / runPipelineStep / maybeEvolve / renderHot） */
    (window.__iv||[]).forEach(function(id){ clearInterval(id); });
    if(runPipelineStep) runPipelineStep=function(){};
    if(maybeEvolve) maybeEvolve=function(){};
    if(seedInitial) seedInitial=function(){};
    /* 覆写核心模拟状态为真实数据 */
    if(typeof R.total==='number'){ S.cash=R.cash; S.posValue=R.posValue; S.pnl=R.pnl; S.total=R.total; S.count=R.count; }
    if(R.tokens!==undefined) S.tokens=R.tokens;
    if(R.orders!==undefined) S.orders=R.orders;
    if(R.markets!==undefined && R.markets.length) S.markets=R.markets;
    if(R.archive!==undefined){ S.archive=R.archive; S.archFilter='all'; }
    /* 重绘 */
    try{ renderMetrics && renderMetrics(); }catch(e){}
    try{ renderPos && renderPos(); }catch(e){}
    try{ renderOrders && renderOrders(); }catch(e){}
    try{ renderMarkets && renderMarkets(); }catch(e){}
    try{ renderArchive && renderArchive(); }catch(e){}
    /* 雷达计数 */
    if(R.radar){
      var ids=['rBuy','rWarn','rWatch','rCold'], keys=['buy','warn','watch','cold'];
      for(var i=0;i<4;i++){ var el=document.getElementById(ids[i]); if(el) el.textContent=R.radar[keys[i]]; }
    }
    /* 真实日志：执行日志 execLog / 扫描日志 scanLog */
    [['execLog',R.execLogs||[]],['scanLog',R.scanLogs||[]]].forEach(function(pair){
      var el=document.getElementById(pair[0]); if(!el) return; el.innerHTML='';
      var items=pair[1]||[];
      if(!items.length){ el.innerHTML='<div class="notice">暂无运行日志</div>'; return; }
      items.slice(0,30).forEach(function(ln){
        var d=document.createElement('div'); d.className='log-item';
        var cls=ln.level==='ERROR'?'down':(ln.level==='WARN'?'warn':'');
        d.innerHTML='<span style="color:var(--muted)">'+ln.time+'</span> <span class="pill '+(ln.level==='ERROR'?'error':'info')+'">'+(ln.level||'INFO')+'</span> <span class="'+cls+'">'+ln.msg+'</span>';
        el.appendChild(d);
      });
    });
    /* TG 真实状态 */
    var tg=document.getElementById('tgPanel');
    if(tg){ tg.innerHTML=''; (R.tg||[]).forEach(function(m){
      var row=document.createElement('div'); row.className='toggle-row';
      row.innerHTML='<span>'+m.name+'</span><div class="toggle '+(m.on?'on':'')+'"></div>'; tg.appendChild(row);
    });
      var tip=document.createElement('div'); tip.className='notice'; tip.style.marginTop='8px';
      tip.textContent=R.tgTip||''; tg.appendChild(tip);
    }
    /* 未接入真实数据源的模块：如实标注待接入 */
    (R.pendingModules||[]).forEach(function(id){
      var el=document.getElementById(id);
      if(el) el.innerHTML='<div class="notice">待接入（需要链上数据源/Key）</div>';
    });
    /* 数据时间戳角标 */
    var ft=document.getElementById('mPnlPct');
    if(ft && R.fetchedAt){
      ft.textContent=ft.textContent.split(' ')[0] + ' @' + String(R.fetchedAt).slice(11,19);
    }
    /* 模拟钱包按钮 → 真实账户提示 */
    var bw=document.getElementById('btnWallet');
    if(bw){ bw.textContent='模拟钱包 · '+R.solUnit; }
    /* 注入成功可见标记 */
    setBadge('真实数据 · 已连接 @' + String(R.fetchedAt||'').slice(11,19), true);
    console.log('[REAL-DASH] injected ok', R.fetchedAt);
  }catch(e){ setBadge('真实数据 · 加载异常 ('+(e&&e.message||e)+')', false); console.error('[REAL-DASH]', e); }
})();
</script>
""".replace("__REAL_DATA_PLACEHOLDER__", f"window.__REAL_DATA__={payload_json};")


def render_real_dashboard(_settings=None) -> None:
    """渲染真实数据大屏（保留 index.html 球体视觉 + 注入真实数据）。"""
    try:
        data = build_dashboard_data()
        payload = build_realdata_payload(data)
    except Exception as e:  # 数据源异常也要能显示布局
        payload = {
            "total": 0, "cash": 0, "posValue": 0, "pnl": 0, "pnlPct": 0, "count": 0,
            "solUnit": "SOL", "tokens": [], "orders": [], "markets": [], "archive": [],
            "radar": {"buy": 0, "warn": 0, "watch": 0, "cold": 0},
            "execLogs": [{"time": _now_bj()[11:19], "level": "ERROR", "msg": f"大屏数据拉取失败: {e}"}],
            "scanLogs": [], "tg": [], "tgTip": "", "pendingModules": [], "fetchedAt": _now_bj(),
        }

    html = _read_dashboard_html()
    payload_json = _safe_json(payload)

    # 1) <head> 最前：拦截 setInterval（停模拟循环）
    html = html.replace("<head>", "<head>\n" + _HEAD_INTERCEPT, 1)
    # 2) </body> 前：注入真实数据 + 应用脚本
    apply_script = _build_apply_script(payload_json)
    html = html.replace("</body>", apply_script + "\n</body>", 1)

    st.components.v1.html(html, height=1000, scrolling=True)