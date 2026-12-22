#!/bin/sh
# Nightly copy of the account database, kept about a week. Run it from cron on the machine that runs the service:
#   17 9 * * * /path/to/backup.sh >>~/orchestra-review-backups/log 2>&1
# The database address is read from the running service, so the password is not written down a second time.
# With REPORT_URL set, each saved copy is reported there, so a monitor can send an email when one is missing.
# Sign-ins are left out: a stolen backup can't hold them, and after a restore everyone signs in again.
set -eu
umask 077
folder=${BACKUP_FOLDER:-$HOME/orchestra-review-backups}
image=${POSTGRES_IMAGE:-postgres:18-alpine}  # at least as new as the database
service=$(docker ps -qf "name=${SERVICE_NAME:-orchestra-review-account}" | head -1)
[ -n "$service" ] || { echo "$(date -u +%FT%TZ) failed: the service is not running"; exit 1; }
mkdir -p "$folder"
file=$folder/account-$(date -u +%F).dump
DATABASE_URL=$(docker exec "$service" printenv DATABASE_URL)
export DATABASE_URL
docker run --rm --network "${DOCKER_NETWORK:-bridge}" -e DATABASE_URL "$image" \
  sh -c 'pg_dump --format=custom --no-owner --no-privileges --exclude-table-data=sessions "$DATABASE_URL"' >"$file.part"
mv "$file.part" "$file"
find "$folder" -name 'account-*.dump*' -mmin +9360 -delete  # 6.5 days, only after a copy that worked
echo "$(date -u +%FT%TZ) saved $(basename "$file"), $(wc -c <"$file" | tr -d ' ') bytes"
[ -z "${REPORT_URL:-}" ] || curl -fsS -o /dev/null -m 10 --retry 3 --retry-all-errors "$REPORT_URL" || echo "$(date -u +%FT%TZ) saved, but not reported"
