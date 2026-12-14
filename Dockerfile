# PDF 术语翻译 Web 应用：单容器镜像（前端静态文件 + FastAPI 后端 + pdf2zh_next/BabelDOC）。
# 部署步骤见 deploy/deploy.md。
#
# 基础镜像从公司 Harbor 的 Docker Hub 代理拉取，npm 和 Python 包从公司 Nexus 代理安装。
# 改用公共源构建时：
#   docker build --build-arg BASE_REGISTRY=docker.io/library \
#     --build-arg NPM_REGISTRY=https://registry.npmjs.org/ --build-arg PIP_INDEX_URL=https://pypi.org/simple .
#
# BabelDOC 的版面模型和字体不在构建时下载，用 deploy/offline-assets/ 里的离线资源包恢复（生成方法见 deploy/deploy.md）。
ARG BASE_REGISTRY=repository-tst.hengrui.com/docker-proxy/library

# ---------- 阶段 1：构建前端 ----------
FROM ${BASE_REGISTRY}/node:24-slim AS frontend
# package-lock.json 里记录的是 registry.npmjs.org 的地址，npm 会把这个主机名换成这里配置的源。
ARG NPM_REGISTRY=https://nexus.hengrui.com/repository/npm-proxy/
WORKDIR /src/frontend
COPY frontend/package*.json ./
RUN npm ci --registry "$NPM_REGISTRY" --no-audit --no-fund
COPY frontend/ ./
RUN npm run build

# ---------- 阶段 2：运行环境 ----------
FROM ${BASE_REGISTRY}/python:3.12-slim-bookworm AS runtime
ARG PIP_INDEX_URL=https://nexus.hengrui.com/repository/pypi-proxy/simple

# 不需要 apt-get：依赖包的 Linux wheel 都自带了 libgomp、libfreetype 等本地库，基础镜像里也有 zlib 和时区数据。
# Debian 软件源在公司 Nexus 上没有代理，不装系统包，构建时就不需要访问 deb.debian.org。
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_PYTHON_DOWNLOADS=never \
    UV_LINK_MODE=copy \
    PATH=/app/.venv/bin:$PATH \
    DATA_DIR=/data

RUN pip install --no-cache-dir --disable-pip-version-check --index-url "$PIP_INDEX_URL" uv==0.13.6

WORKDIR /app

# 按 uv.lock 导出带哈希的依赖清单，再从公司 PyPI 代理安装：uv.lock 里写死了 pypi.org 的下载地址，
# uv sync 不能换源；导出后用 --index-url 安装，哈希校验保证装的仍是锁定的那些文件。
# babeldoc 用恒瑞 fork 的 wheel（ADR 0002），清单里按路径引用 vendor/wheels/。
COPY pyproject.toml uv.lock .python-version ./
COPY vendor/wheels ./vendor/wheels
RUN uv export --frozen --no-dev --no-emit-project --no-header -o /tmp/requirements.txt \
    && uv venv /app/.venv \
    && uv pip install --python /app/.venv/bin/python --index-url "$PIP_INDEX_URL" --no-cache -r /tmp/requirements.txt \
    && rm /tmp/requirements.txt \
    && python -c "import babeldoc._rust_il, cv2, onnxruntime, pymupdf, freetype"

# COPY 多个目录到同一目标时会把目录内容摊平，所以逐个复制
COPY backend ./backend
COPY alembic ./alembic
COPY alembic.ini ./
COPY docker/entrypoint.sh ./entrypoint.sh
COPY --from=frontend /src/frontend/dist /app/frontend/dist
RUN chmod +x /app/entrypoint.sh

# 用普通用户运行。BabelDOC 的资源和翻译缓存放在 ~/.cache/babeldoc，所以要有主目录，资源也以这个用户身份恢复。
RUN useradd --system --uid 10001 --create-home --home-dir /home/translator translator \
    && mkdir -p /data && chown translator:translator /data
USER translator

COPY --chown=translator:translator deploy/offline-assets/ /tmp/offline-assets/
RUN set -e; pkg=$(ls /tmp/offline-assets/offline_assets_*.zip); \
    babeldoc --restore-offline-assets "$pkg"; \
    rm -rf /tmp/offline-assets

VOLUME /data
EXPOSE 8000
# 部署在子路径下时 /health 也带前缀（BASE_PATH）
HEALTHCHECK --interval=30s --timeout=5s --start-period=60s \
    CMD python -c "import os, urllib.request; urllib.request.urlopen('http://127.0.0.1:8000' + os.environ.get('BASE_PATH', '').rstrip('/') + '/health', timeout=4)" || exit 1
ENTRYPOINT ["/app/entrypoint.sh"]
