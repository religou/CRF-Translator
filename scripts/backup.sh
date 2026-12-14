#!/usr/bin/env bash
# CRF 翻译的每日备份：导出 MySQL，并打包术语快照（永久保留的数据，不在数据库里）。
# 在 Docker 宿主机上由 cron 执行，例如：
#   40 3 * * * /opt/translator/scripts/backup.sh >> /var/log/translator-backup.log 2>&1
set -euo pipefail

CONTAINER="${MYSQL_CONTAINER:-translator-mysql}"
DATA_DIR="${DATA_DIR:-/data/translator/data}"
BACKUP_DIR="${BACKUP_DIR:-/data/translator/backup}"
KEEP_DAYS="${KEEP_DAYS:-14}"

mkdir -p "$BACKUP_DIR"
stamp="$(date +%Y%m%d-%H%M%S)"

# 数据库密码取自 MySQL 容器自己的环境变量，脚本里不保存任何密码。
db="$BACKUP_DIR/translator-$stamp.sql.gz"
docker exec "$CONTAINER" sh -c \
  'MYSQL_PWD="$MYSQL_ROOT_PASSWORD" exec mysqldump -uroot --single-transaction --no-tablespaces "$MYSQL_DATABASE"' \
  | gzip > "$db.tmp"
mv "$db.tmp" "$db"

# 上传的 PDF 和译文 PDF 保留 30 天后自动删除，不备份；术语快照记录每个任务用的术语，永久保留。
snap="$BACKUP_DIR/translator-snapshots-$stamp.tar.gz"
tar -czf "$snap.tmp" -C "$DATA_DIR" snapshots
mv "$snap.tmp" "$snap"

find "$BACKUP_DIR" -name 'translator-*.gz' -mtime +"$((KEEP_DAYS - 1))" -delete
echo "$(date '+%F %T') backup written: $db $snap"
