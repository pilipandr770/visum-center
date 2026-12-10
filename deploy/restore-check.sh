#!/bin/sh
# Проверка, что последняя копия базы восстанавливается: поднимает временный postgres, загружает дамп, считает записи.
set -eu
DEST=${DEST:-/var/backups/visum-center}
LAST=$(ls -1t "$DEST"/db-*.sql.gz | head -1)
NAME=visum-restore-check-$$
docker run -d --rm --name "$NAME" -e POSTGRES_PASSWORD=check -e POSTGRES_USER=visum -e POSTGRES_DB=visum postgres:16 > /dev/null
trap 'docker stop "$NAME" > /dev/null' EXIT
for i in $(seq 1 30); do docker exec "$NAME" pg_isready -U visum > /dev/null 2>&1 && break; sleep 1; done
sleep 2
gzip -dc "$LAST" | docker exec -i "$NAME" psql -q -U visum -d visum > /dev/null
echo "restored $LAST: users=$(docker exec "$NAME" psql -tA -U visum -d visum -c 'select count(*) from users') cases=$(docker exec "$NAME" psql -tA -U visum -d visum -c 'select count(*) from cases')"
