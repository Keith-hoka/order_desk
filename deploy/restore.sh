#!/bin/sh
# Put the database back from a dump the backup service wrote. Everything
# entered after that dump is lost. Run it from this directory:
#
#   ./restore.sh backups/order_desk-20261201T020000Z.dump
set -eu
dump="${1:?usage: ./restore.sh backups/<file>.dump}"
test -s "$dump" || { echo "no such dump: $dump" >&2; exit 1; }
compose="docker compose -f compose.prod.yml"

# a dump that cannot be read must not cost the database it was meant to replace
$compose exec -T postgres pg_restore --list < "$dump" > /dev/null || {
  echo "this dump cannot be read; nothing was changed" >&2
  exit 1
}
$compose stop api worker web backup
$compose exec -T postgres dropdb -U order_desk --if-exists --force order_desk
$compose exec -T postgres createdb -U order_desk order_desk
$compose exec -T postgres pg_restore -U order_desk -d order_desk --no-owner --exit-on-error < "$dump"
$compose start api worker web backup
echo "restored from $dump"
