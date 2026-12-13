# Solana 一级市场监控与决策平台

专为 Solana 新币 / Meme 一级市场打造的**专业级监控台**：手动添加合约地址 → 自动检索信息 → 实时行情/量能/结构监控 → AI 综合研判 → Telegram 自动推送。深色科技金融风，桌面/手机均可通过浏览器访问。

> 只做 Solana 链一级市场（新币/Meme），不支持合约、主流币；所有币种均由你手动添加合约地址，自动完成后续全部检索与筛选。

---

## 一、功能总览

| 模块 | 说明 |
| --- | --- |
| 币种管理 | 左侧栏仅需粘贴 **Solana 合约地址**，自动拉取币种信息；SQLite 持久化，重启不丢 |
| 自动检索 | 项目方官方 X/官网、相关 KOL 提及、大户/聪明钱地址（链上 Top 持有者）、疑似庄家/控盘信号，展示关键摘要与质量筛选结果 |
| 币种监控 | 实时价格、市值、流动性、持有人、涨跌幅；5m/15m/30m/1h/4h 成交量与量比；多周期 K 线叠加 EMA(5/9/12/21/50)；对称性结构识别与标注 |
| 大盘监控 | 以 BTC 为基准，偏离基线 ±5% 触发异常提醒；政策/监管/宏观消息检索（Google News）；市场情绪与异常提示醒目区域 |
| AI 研判 | 基于全部监控数据，输出买入点位 / 止盈 / 止损 / 观察优先级 / 信心度，卡片式展示；未配置 LLM Key 时自动使用规则引擎基线，永不 Mock |
| Telegram 推送 | 买入/卖出止盈/止损建议、大盘异常、政策消息、量能异动、对称结构形成，自动推送；可开关、可配置冷却 |
| 可视化 | 深色金融风、响应式、自动刷新（默认 60s，可调） |

---

## 二、技术方案与数据流

```
┌────────────┐   ┌──────────────┐   ┌───────────────┐   ┌──────────┐
│  用户输入   │ → │  数据源客户端  │ → │  分析/指标引擎 │ → │ Streamlit │
│ 合约地址    │   │ DexScreener   │   │  EMA/量比/对称 │   │  深色UI   │
└────────────┘   │ GeckoTerminal │   │  评分/建议/研判 │   │  仪表盘   │
   │             │ CoinGecko     │   └───────┬───────┘   └─────┬────┘
   ▼             │ Solana RPC    │           ▼                 ▼
┌────────────┐   │ Google News   │   ┌──────────────┐   ┌──────────────┐
│ SQLite 持久化│ ← │ Jupiter(备用)  │ → │ Telegram Bot  │ → │  手机随时查看 │
└────────────┘   └───────────────┘   └──────────────┘   └──────────────┘
```

**数据源（全部公开免费，按顺序/配置使用）**

| 数据 | 来源 | 说明 |
| --- | --- | --- |
| 价格/市值/流动性/成交额/涨跌 | [DexScreener](https://dexscreener.com/)（免 Key） | 币对级实时数据，含项目方官网/X/Telegram 链接 |
| 多周期 K 线（5m/15m/30m/1h/4h） | [GeckoTerminal](https://www.geckoterminal.com/)（免 Key） | OHLCV，30m 由 15m 重采样 |
| BTC 价格/24h 涨跌/市值 | [CoinGecko](https://www.coingecko.com/)（免 Key） | 大盘基线监控（Binance 备用） |
| 持有者/垛码集中度 | [Solana 公共 RPC](https://api.mainnet-beta.solana.com) | getTokenSupply / getTokenLargestAccounts，Top 20 大户真实链上地址 |
| 持有人总数等增强字段 | Birdeye（可选，免费额度需 Key） | 配置 `BIRDEYE_API_KEY` 后启用 |
| 政策/宏观消息 | Google News RSS（免 Key） | 关键词命中监管/政策类消息 |
| KOL/项目方检索 | Google News + 官方链接聚合 | 结合 LLM（可选）做质量筛选与摘要 |
| AI 综合研判 | OpenAI 兼容端点（可选） | 支持 OpenAI / DeepSeek / 火山方舟 / OpenRouter / Ollama |

---

## 三、快速开始（本地）

```bash
# 1. 安装依赖（Python 3.10+）
pip install -r requirements.txt
# 或：uv venv && uv pip install -r requirements.txt

# 2. 配置环境变量（默认已写好你的 Telegram Token / Chat ID）
cp .env.example .env

# 3. 启动
streamlit run app.py
# 浏览器打开 http://localhost:8501
```

### 3.1 Telegram 推送测试（重要）

```bash
python scripts/test_telegram.py
```

- 期望输出 `✅ 推送成功！` 并在你的 Telegram 收到一条 `🧪 Solana 监控测试消息`。
- 第一次使用：先在 Telegram 中给该 Bot 发任意消息（如 `/start`），以确保 `TELEGRAM_CHAT_ID` 能收到推送。
- 若失败，按脚本输出的排查建议逐项检查（Token 有效性、Chat ID、网络能否访问 `api.telegram.org`）。

### 3.2 验证 AI 研判是否生效

- 配置 `LLM_API_KEY` / `LLM_BASE_URL` / `LLM_MODEL`（OpenAI 兼容端点均可）后重启；
- 在左侧添加任一币种，主区域「AI 判断建议」卡片会标注 `source=llm`；未配置时标注 `rule_engine`，平台始终可用。

### 3.3 运行自测

```bash
python -m pytest tests/test_core.py -v     # 单元测试（无需外网）
python scripts/smoke_test.py               # 集成冒烟（含真实 LLM 调用，若配置了 Key）
```

---

## 四、部署方案（7×24 小时可访问）

### 方案 1：Streamlit Community Cloud（免费，推荐入门）

1. 把本项目推送到 GitHub 仓库；
2. 打开 <https://streamlit.io/cloud> → Create app → 选择该仓库 → **Main file path 填 `app.py`**；
3. **Secrets**：打开 Settings → Secrets，填入 `.env` 内容（复制粘贴即可，也可只填需要覆盖的项）：
   ```
   TELEGRAM_BOT_TOKEN=9256274366:...
   TELEGRAM_CHAT_ID=2058313485
   TELEGRAM_ENABLED=true
   LLM_API_KEY=...        # 可选
   LLM_BASE_URL=...       # 可选
   ```
4. Deploy 完成，用分配的公开 URL 即可在电脑/手机随时打开。

### 方案 2：VPS + Docker（更稳定，推荐长期使用）

```bash
# 1. 准备 .env
cp .env.example .env && vim .env

# 2. 构建 & 启动（含自动重启，数据卷挂载持久化）
docker compose up -d --build

# 3. 访问 http://<你的VPS-IP>:8501

# 4. 建议：外层再加 Nginx/Caddy 反向代理和 HTTPS 证书（如用 Caddy 一行即可配置自动证书）
```

常用运维命令：

```bash
docker compose logs -f --tail=200 solana-monitor   # 查看日志
docker compose restart                              # 重启
docker compose pull && docker compose up -d         # 升级
```

> 数据持久化：SQLite 文件保存在 `/app/data/solana_monitor.db`（已挂载卷），重启/升级不会丢失币种与历史。

### 方案 3：平台 / HTTP 网关部署（FastAPI 形态，兼容 Coze 等 serverless 平台）

> 本仓库同时提供 **两种运行形态**（共享同一核心引擎，数据分析逻辑完全相同）：
> - **Streamlit 形态**：`app.py`（本目录相对自包含），用于本地 / Streamlit Cloud / VPS，UI 由 Streamlit 渲染；
> - **FastAPI 形态**：`<workspace>/src/solana_server.py` + `<workspace>/src/solana/`（平台根目录、无 WebSocket 依赖），UI 为自包含 HTML，适合 Coze 平台 veFaas 等仅支持 HTTP 的运行时，**浏览器直接访问端口根路径即可**。

若你的项目被部署到 **Coze 平台（veFaas runtime）**：

1. 平台构建与启动入口已自动切换（根目录 `scripts/http_run.sh` 检测到 `src/solana_server.py` 后会优先启动 Solana 监控服务）；
2. 端口：平台通过 `DEPLOY_RUN_PORT` 注入，服务自动监听该端口；本地手动启动：
   ```bash
   cd <workspace> && python src/solana_server.py -p 9000
   # 浏览器打开 http://localhost:9000/
   ```
3. 关键环境变量（平台环境变量或根目录 `.env` 均可）：
   ```
   TELEGRAM_BOT_TOKEN=9256274366:...
   TELEGRAM_CHAT_ID=2058313485
   TELEGRAM_ENABLED=true
   REFRESH_INTERVAL_SECONDS=45      # 行情刷新节流，避免打爆公开数据源限流
   SOLANA_API_PREFIX=/solana/api    # 若网关挂在子路径下再调整
   LLM_API_KEY=...                  # 可选，AI 大模型研判（OpenAI 兼容）
   LLM_BASE_URL=...                 
   LLM_MODEL=...
   BIRDEYE_API_KEY=...              # 可选，增强持有人总数
   ```
4. 主要端点：
   | 端点 | 说明 |
   | --- | --- |
   | `GET /` 或 `GET /solana/` | 深色金融风仪表盘（手机自适应） |
   | `GET /solana/api/overview` | 大盘 + 新闻 + 全部币种摘要（前端轮询） |
   | `GET /solana/api/token/{address}` | 单币详情（K线/量能/结构/建议/检索） |
   | `POST /solana/api/tokens` `DELETE /solana/api/tokens/{address}` | 添加 / 移除币种 |
   | `POST /solana/api/refresh` | 手动刷新（可 `force_ai` / `force_research` 强制重算） |
   | `POST /solana/api/settings` | 保存推送开关（持久化、立即生效） |
   | `POST /solana/api/telegram/test` | 发送测试推送验证 Telegram |

> ⚠️ 平台 Heroku 类无持久磁盘环境：SQLite 文件位于运行容器内，重启会丢失币种记录；**长稳运行请使用方案 2（VPS + Docker 挂载数据卷）**，或在平台侧挂载持久存储后通过 `DB_PATH` 指向。

---

## 五、推送规则与配置

| 触发场景 | 推送开关 |
| --- | --- |
| AI 给出新买入建议 | `PUSH_BUY` |
| AI 给出卖出/止盈建议 | `PUSH_SELL` |
| AI 给出止损建议 | `PUSH_STOP` |
| 大盘异常（BTC 偏离基线 ≥5%） | `PUSH_MARKET` |
| 重大政策/监管消息 | `PUSH_POLICY` |
| 量能异常放大（量比 ≥2） | `PUSH_VOLUME` |
| 对称三角结构形成 | `PUSH_SYMMETRY` |

- 总开关：`TELEGRAM_ENABLED`（默认 true）；
- 冷却去重：`ALERT_COOLDOWN_MINUTES`（默认 15 分钟，同币同场景不重复轰炸）；
- 界面左侧「设置」面板也可实时开关各推送场景（写入运行内存，立即生效）；
- 所有推送使用 HTML 格式，含币种名、建议类型、点位与简要理由，点击直达 DexScreener。

---

## 六、AI 研判说明

- **规则引擎（默认，无需任何 Key）**：对动量、量能、流动性、浓度、结构、时效做加权评分（0-100），输出建议卡（买入/观望/卖出/止损、入场/止盈/止损点位、优先级、信心度、理由），并标注风险项；
- **LLM 增强（可选）**：配置任一 OpenAI 兼容端点后，模型基于上述全部指标输出同构 JSON 建议；涉及 `buy` 时还会进一步结合检索到的 KOL/大户/项目方动态给出策略语法；
- 建议仅为数据驱动参考，不构成投资建议；新币/Meme 高波动高风险，务必控制仓位。

---

## 七、项目结构

```
solana-monitor/
├── app.py                    # Streamlit 入口
├── requirements.txt
├── .env.example              # 环境变量示例（含 Telegram 默认值）
├── Dockerfile / docker-compose.yml
├── .streamlit/config.toml    # 深色主题
├── config/settings.py        # 配置加载（env + 默认值）
├── core/
│   ├── storage.py            # SQLite 持久化（币种/快照/BTC/告警/检索缓存）
│   ├── dex_client.py         # DexScreener/GeckoTerminal/Jupiter/Solana RPC
│   ├── market_client.py      # BTC 大盘 + Google News 政策消息
│   ├── indicators.py         # EMA、量比、对称结构识别、绘图叠加层
│   ├── analysis.py           # 指标聚合 + 规则评分 + 风险项
│   ├── ai_advisor.py         # AI/规则综合研判（OpenAI 兼容 + 降级）
│   ├── research.py           # 自动检索：项目方/KOL/大户/庄家筛选
│   ├── telegram_notifier.py  # Telegram 推送构建与编排
│   └── engine.py             # 刷新周期编排
├── ui/                       # 深色样式与组件（卡片/K线/横幅）
├── scripts/
│   ├── test_telegram.py      # Telegram 自测（真实发送）
│   └── smoke_test.py         # 集成冒烟测试
└── tests/test_core.py        # 单元测试（无需外网）
```

---

## 八、常见问题

- **添加合约地址后显示「行情获取失败」**：确认地址为 Solana 网络代币（Mint 地址）；若为新上币，DexScreener 尚未收录时稍后再试；GeckoTerminal 未收录时 K 线区域会提示降级。
- **K 线一直显示不出**：免费接口有频率限制（约 30 次/分），币种较多时自动间隔重试；可调大界面刷新间隔。
- **想限制某币历史不丢失但不出现在列表**：移除币种为软删除（active=0），记录仍保留在数据库。
- **手机上看挤**：页面为响应式，窄屏自动单列排版；建议配合手机浏览器「添加到主屏幕」。

> ⚠️ 免责声明：本项目仅用于行情监控与信息整合，所有 AI 建议仅供参考，不构成投资建议。一级市场风险极高，请自行判断并控制风险。
---

## 🧠 多智能体控制台（文档第二步）

侧边栏勾选 **「🧠 多智能体控制台」** 进入四智能体流水线：

- **接口一**：输入 Solana 合约地址 → `RECON侦查 → RESEARCH调研 → CHART图表 → BRAIN大脑` 流水线 → 买入/止盈/止损/优先级/信心 + BTC±5% 风控 + 自动交易暂停判定
- **接口二**：策略文本学习（如"放量突破买入，止盈30%，止损8%，仓位5%"）→ 自动提取参数写入知识库并应用到 BRAIN
- **自我进化**：每个角色 SQLite 持久化参数 → 每 N 笔自动进化（案例→根因→调参→进化日志）→ 一键重置/一键进化
- **真实数据源**：DexScreener 行情、Solana RPC 链上权限/持仓集中度、GeckoTerminal K线、CoinGecko BTC，均为免费公开 API；Birdeye Key 可增强；数据源不可达时**诚实降级**（标记 na/需要Key），绝不伪造

相关文件：`core/multi/`（agents/ 四角色、pipeline、strategy_parser、db、llm_advisor 可选 LLM）

---

## 💸 收益面板 · 300 SOL 模拟资金自主交易

侧边栏勾选 **「💸 收益面板」** 进入模拟交易闭环：

- **300 SOL 模拟资金账户**（以实时 SOL 价格折算 USD），存入 Supabase `paper_account`
- **真实行情**：DexScreener `/token-boosts/top` 候选 → 多智能体流水线研判 → 买入/止盈/止损
- **风控**：单笔 ≤20% 权益、最多 10 仓位、单币 5 分钟冷却、单笔 ≥$10、含 1.5% 滑点 + 0.1% 手续费
- **持久化**：账户/持仓/交易/决策/日志全部落 Supabase（重启/休眠不丢）
- **两种运行方式**：点「🔄 初始化并扫描交易一轮」手动；勾选「⏱ 自动交易（每 60s 一轮）」则页面保持打开即可持续运行（Streamlit Community Cloud 空闲会休眠，需保持页面打开）
- **通知**：买卖/止盈止损自动推送 Telegram（需配置 `TELEGRAM_BOT_TOKEN` / `TELEGRAM_CHAT_ID`）

### Streamlit Cloud Secrets 必填

| Key | 说明 |
|---|---|
| `COZE_SUPABASE_URL` | Supabase 项目 URL |
| `COZE_SUPABASE_ANON_KEY` | anon key（RLS 已启用，无需 policy） |
| `COZE_SUPABASE_SERVICE_ROLE_KEY` | service_role key，模拟交易引擎用其读写（绕过 RLS） |
| `TELEGRAM_BOT_TOKEN` / `TELEGRAM_CHAT_ID` | Telegram 推送（可选，未配置则跳过通知） |

相关文件：`core/paper/`（storage 云存储 / engine 撮合风控 / scanner 扫描执行 / notify 推送 / console 收益面板）
