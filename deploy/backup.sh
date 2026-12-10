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

# Внешняя копия (Cloudflare R2 или любое S3-хранилище), если есть файл настроек OFFSITE_ENV:
#   R2_ACCOUNT_ID=..  R2_ACCESS_KEY_ID=..  R2_SECRET_ACCESS_KEY=..  R2_BUCKET=..  [R2_ENDPOINT=https://<id>.eu.r2.cloudflarestorage.com для бакета в ЕС]  [OFFSITE_KEEP_DAYS=30]
# Перед отправкой всё шифруется AES-256 ключом из BACKUP_KEY_FILE. Ключ храните ещё и вне сервера, иначе копию не открыть.
OFFSITE_ENV=${OFFSITE_ENV:-/root/visum-center-offsite.env}
BACKUP_KEY_FILE=${BACKUP_KEY_FILE:-/root/visum-center-backup.key}
if [ -f "$OFFSITE_ENV" ]; then
  . "$OFFSITE_ENV"
  [ -s "$BACKUP_KEY_FILE" ] || { openssl rand -base64 48 > "$BACKUP_KEY_FILE"; chmod 600 "$BACKUP_KEY_FILE"; }
  BUNDLE="$DEST/visum-$STAMP.tar.enc"
  tar cf - -C "$DEST" "db-$STAMP.sql.gz" "files-$STAMP.tgz" "env-$STAMP" \
    | openssl enc -aes-256-cbc -pbkdf2 -iter 200000 -salt -pass file:"$BACKUP_KEY_FILE" > "$BUNDLE"
  RC="docker run --rm -v $DEST:/b:ro -e RCLONE_CONFIG_R2_TYPE=s3 -e RCLONE_CONFIG_R2_PROVIDER=Cloudflare
      -e RCLONE_CONFIG_R2_ACCESS_KEY_ID=$R2_ACCESS_KEY_ID -e RCLONE_CONFIG_R2_SECRET_ACCESS_KEY=$R2_SECRET_ACCESS_KEY
      -e RCLONE_CONFIG_R2_ENDPOINT=${R2_ENDPOINT:-https://$R2_ACCOUNT_ID.r2.cloudflarestorage.com} -e RCLONE_CONFIG_R2_NO_CHECK_BUCKET=true rclone/rclone:1.68"
  $RC copyto "/b/visum-$STAMP.tar.enc" "r2:$R2_BUCKET/visum-$STAMP.tar.enc"
  $RC delete --min-age "${OFFSITE_KEEP_DAYS:-30}d" "r2:$R2_BUCKET" --include "visum-*.tar.enc"
  rm -f "$BUNDLE"
  echo "$(date -Is) offsite ok r2:$R2_BUCKET/visum-$STAMP.tar.enc"
fi

find "$DEST" -maxdepth 1 -type f \( -name 'db-*' -o -name 'files-*' -o -name 'env-*' \) -mtime +"$KEEP_DAYS" -delete
echo "$(date -Is) ok db=$(du -h "$DEST/db-$STAMP.sql.gz" | cut -f1) files=$(du -h "$DEST/files-$STAMP.tgz" | cut -f1)"
