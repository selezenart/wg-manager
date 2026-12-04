#!/bin/sh
# Nightly backup of the database and the receipt files. Run on the server from cron:
#   15 3 * * * /home/deploy/wg-manager/deploy/backup.sh >> /home/deploy/backup.log 2>&1
# Keeps the last $KEEP_DAYS days in ./backups. Copy that folder off the server
# from time to time (e.g. with rsync) so a broken disk doesn't take the backups too.
set -eu

cd "$(dirname "$0")/.."
COMPOSE="docker compose -f docker-compose.prod.yml"
KEEP_DAYS="${KEEP_DAYS:-14}"
STAMP=$(date +%Y-%m-%d_%H%M)
mkdir -p backups

# Database: plain SQL, compressed. Restore into an EMPTY database (tested):
#   C="docker compose -f docker-compose.prod.yml"
#   $C stop web worker beat
#   $C exec -T db sh -c 'dropdb -U "$POSTGRES_USER" "$POSTGRES_DB" && createdb -U "$POSTGRES_USER" "$POSTGRES_DB"'
#   gunzip -c backups/db_<stamp>.sql.gz | $C exec -T db \
#     sh -c 'psql -q -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB"'
#   $C exec -T web tar -xzf - -C /app < backups/media_<stamp>.tar.gz   # after: $C up -d
#   $C up -d
$COMPOSE exec -T db sh -c 'pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" --no-owner' \
    | gzip > "backups/db_${STAMP}.sql.gz"

# Receipts (media volume), read through the web container.
$COMPOSE exec -T web tar -czf - -C /app media > "backups/media_${STAMP}.tar.gz"

find backups -name 'db_*.sql.gz' -mtime +"$KEEP_DAYS" -delete
find backups -name 'media_*.tar.gz' -mtime +"$KEEP_DAYS" -delete
echo "$(date -Iseconds) backup ok: db_${STAMP}.sql.gz media_${STAMP}.tar.gz"
