# Восстановление из внешней копии (Cloudflare R2)
1. Скачать `visum-<дата>.tar.enc` из бакета (панель Cloudflare → R2 → бакет → Download).
2. Расшифровать ключом из `/root/visum-center-backup.key` (копия ключа должна храниться вне сервера):
   `openssl enc -d -aes-256-cbc -pbkdf2 -iter 200000 -pass file:backup.key -in visum-<дата>.tar.enc | tar xf -`
3. Внутри: `db-*.sql.gz` (база), `files-*.tgz` (том /data), `env-*` (.env с ключами).
4. На новом сервере: положить .env, поднять `db`, `gunzip -c db-*.sql.gz | docker compose exec -T db psql -U visum -d visum`,
   распаковать `files-*.tgz` в том appdata, поднять `app`.
