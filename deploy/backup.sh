#!/bin/sh
# Ночная резервная копия Visumcenter: база (pg_dump), файлы дел (зашифрованы Fernet) и .env (в нём ключ расшифровки).
# Запуск из cron: 45 3 * * * /docker/visum-center/deploy/backup.sh >> /var/log/visum-center-backup.log 2>&1
# Копии лежат в /var/backups/visum-center (вне папки проекта), хранятся KEEP_DAYS дней.
set -eu
APP_DIR=${APP_DIR:-/docker/visum-center}
DEST=${DEST:-/var/backups/visum-center}
KEEP_DAYS=${KEEP_DAYS:-14}
COMPOSE="docker compose -f $APP_DIR/docker-compose.traefik.yml"
STAMP=$(date +%Y%m%d-%H%M)
umask 077
mkdir -p "$DEST"
cd "$APP_DIR"

$COMPOSE exec -T db sh -c 'pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" --no-owner' | gzip -9 > "$DEST/db-$STAMP.sql.gz.part"
$COMPOSE exec -T app tar czf - -C /data . > "$DEST/files-$STAMP.tgz.part"
cp "$APP_DIR/.env" "$DEST/env-$STAMP.part"

# пустая или битая копия — ошибка, старые копии не трогаем
gzip -t "$DEST/db-$STAMP.sql.gz.part"
[ "$(gzip -dc "$DEST/db-$STAMP.sql.gz.part" | head -c 100000 | grep -c 'PostgreSQL database dump')" -ge 1 ]
tar tzf "$DEST/files-$STAMP.tgz.part" > /dev/null
for f in db-$STAMP.sql.gz files-$STAMP.tgz env-$STAMP; do mv "$DEST/$f.part" "$DEST/$f"; done

find "$DEST" -maxdepth 1 -type f \( -name 'db-*' -o -name 'files-*' -o -name 'env-*' \) -mtime +"$KEEP_DAYS" -delete
echo "$(date -Is) ok db=$(du -h "$DEST/db-$STAMP.sql.gz" | cut -f1) files=$(du -h "$DEST/files-$STAMP.tgz" | cut -f1)"
