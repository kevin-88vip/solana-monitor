# ============================================================
# 方案2：VPS + Docker 部署
# ============================================================
# 构建 & 运行：
#   docker compose up -d --build
# 或：
#   docker build -t solana-monitor .
#   docker run -d --name solana-monitor -p 8501:8501 \
#     --env-file .env -v $(pwd)/data:/app/data solana-monitor
# 访问：http://<你的VPS-IP>:8501
#
# 建议在最外层再加一层 Nginx/Caddy 反向代理 + HTTPS 证书。
FROM python:3.12-slim

WORKDIR /app

# 安装依赖
COPY requirements.txt .
RUN apt-get update \
    && apt-get install -y --no-install-recommends curl \
    && rm -rf /var/lib/apt/lists/* \
    && pip install --no-cache-dir -r requirements.txt

# 复制代码
COPY . .

# 数据目录持久化（币种、快照、检索缓存）
RUN mkdir -p /app/data

EXPOSE 8501

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s \
  CMD curl -f http://localhost:8501/_stcore/health || exit 1

CMD ["streamlit", "run", "app.py", "--server.port=8501", "--server.address=0.0.0.0"]