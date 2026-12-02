#!/usr/bin/env bash
# Dump the database to <dir>/bidbench-<timestamp>.sql.gz, and the file store (FILES_DIR, the uploaded
# files, D-014) to <dir>/bidbench-files-<timestamp>.tar.gz; drop both older than KEEP_DAYS (14).
#   bash scripts/backup-db.sh /backups
# Works in two places:
#   inside a container that has DATABASE_URL (the nightly backup service, the api image)
#   on the host next to docker-compose.yml, where it goes through the db container
set -euo pipefail
DIR="${1:-./backups}"
KEEP_DAYS="${KEEP_DAYS:-14}"
mkdir -p "$DIR"
STAMP="$(date -u +%Y%m%d-%H%M%S)"
OUT="$DIR/bidbench-$STAMP.sql.gz"

if [ -n "${DATABASE_URL:-}" ]; then
  # SQLAlchemy's URL names the driver; libpq wants plain postgresql://
  URL="${DATABASE_URL/postgresql+psycopg:/postgresql:}"
  pg_dump --no-owner --no-privileges "$URL" | gzip > "$OUT"
else
  if [ -f .env ]; then set -a; . ./.env; set +a; fi
  docker compose exec -T db pg_dump --no-owner --no-privileges -U bidbench bidbench | gzip > "$OUT"
fi

SIZE=$(wc -c < "$OUT" | tr -d ' ')
if [ "$SIZE" -lt 1000 ]; then echo "backup looks empty ($SIZE bytes): $OUT" >&2; exit 1; fi

# The files next to the rows: inside a container FILES_DIR is set; on the host go through the api container.
FILES_OUT="$DIR/bidbench-files-$STAMP.tar.gz"
if [ -n "${FILES_DIR:-}" ] && [ -d "$FILES_DIR" ]; then
  tar -czf "$FILES_OUT" -C "$FILES_DIR" .
elif [ -z "${DATABASE_URL:-}" ]; then
  docker compose exec -T api tar -cz -C /data/files . > "$FILES_OUT"
fi
find "$DIR" -name 'bidbench-*.sql.gz' -mtime "+$KEEP_DAYS" -delete
find "$DIR" -name 'bidbench-files-*.tar.gz' -mtime "+$KEEP_DAYS" -delete
echo "backup written: $OUT ($SIZE bytes)$( [ -f "$FILES_OUT" ] && echo " and $FILES_OUT ($(wc -c < "$FILES_OUT" | tr -d ' ') bytes)"), keeping $KEEP_DAYS days in $DIR"
