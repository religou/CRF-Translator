#!/bin/sh
set -e

# 启动前执行数据库迁移
alembic upgrade head

# 翻译任务队列在进程内，只能 1 个 worker
exec uvicorn backend.main:create_app --factory --host 0.0.0.0 --port 8000 --workers 1
