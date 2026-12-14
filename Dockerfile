# PDF 术语翻译 Web 应用：单容器镜像（前端静态文件 + FastAPI 后端 + pdf2zh_next/BabelDOC）。
# 构建：docker build -t translator:latest .
# 部署说明见 docs/部署说明.md。
#
# 离线构建（构建机不能访问外网时）：
#   1. 在一台联网机器上（装 vendor/wheels/ 里同版本的 babeldoc，资源版本与上游 0.7.1 相同）执行：
#        babeldoc --generate-offline-assets <目录>
#      生成资源包（zip 文件），复制到构建上下文，例如 ./offline-assets/<资源包文件名>。
#   2. 把下方 "RUN babeldoc --warmup" 替换为：
#        COPY offline-assets/<资源包文件名> /tmp/<资源包文件名>
#        RUN babeldoc --restore-offline-assets /tmp/<资源包文件名> && rm /tmp/<资源包文件名>
#   注意 .dockerignore 排除了 *.pdf 等文件，资源包本身不受影响。
#   此外 npm ci 与 uv sync 也需要访问包仓库，离线环境需配置内部镜像源。

# ---------- 阶段 1：构建前端 ----------
FROM node:24-slim AS frontend
WORKDIR /src/frontend
COPY frontend/package*.json ./
RUN npm ci
COPY frontend/ ./
RUN npm run build

# ---------- 阶段 2：运行环境 ----------
FROM python:3.12-slim-bookworm AS runtime

# libglib2.0-0、libgomp1：BabelDOC 依赖的 opencv / onnxruntime 运行库
# tzdata：让运行时的 TZ 环境变量（如 Asia/Shanghai）生效
RUN apt-get update \
    && apt-get install -y --no-install-recommends libglib2.0-0 libgomp1 tzdata \
    && rm -rf /var/lib/apt/lists/*

RUN pip install --no-cache-dir uv==0.13.6

WORKDIR /app

# 使用镜像自带的 Python 3.12，不让 uv 下载解释器
ENV UV_PYTHON_DOWNLOADS=never \
    UV_LINK_MODE=copy

COPY pyproject.toml uv.lock .python-version ./
# babeldoc 用恒瑞 fork 的 wheel（ADR 0002），uv.lock 按路径引用 vendor/wheels/
COPY vendor/wheels ./vendor/wheels
RUN uv sync --frozen --no-dev --no-install-project

# COPY 多个目录到同一目标时会把目录内容摊平，所以逐个复制
COPY backend ./backend
COPY alembic ./alembic
COPY alembic.ini ./
COPY docker/entrypoint.sh ./entrypoint.sh
RUN chmod +x /app/entrypoint.sh
COPY --from=frontend /src/frontend/dist /app/frontend/dist

ENV PATH=/app/.venv/bin:$PATH \
    DATA_DIR=/data \
    PYTHONUNBUFFERED=1

# 下载并校验 BabelDOC 所需的版面模型与字体，打进镜像，运行时无需联网下载
RUN babeldoc --warmup

VOLUME /data
EXPOSE 8000
ENTRYPOINT ["/app/entrypoint.sh"]
