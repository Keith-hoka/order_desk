#!/bin/sh
# Runs in the backup service: dump the database into /backups once a day and
# drop dumps older than BACKUP_KEEP_DAYS. A dump is written under a .part name
# and renamed when complete, so a file named *.dump is always a whole one.
set -eu
umask 077
while true; do
  name="order_desk-$(date -u +%Y%m%dT%H%M%SZ).dump"
  if pg_dump -h postgres -U order_desk -Fc -f "/backups/$name.part" order_desk; then
    mv "/backups/$name.part" "/backups/$name"
    find /backups -name 'order_desk-*.dump' -mtime "+${BACKUP_KEEP_DAYS:-14}" -delete
    echo "backup written: $name"
    sleep "${BACKUP_EVERY_SECONDS:-86400}"
  else
    rm -f "/backups/$name.part"
    echo "backup failed; trying again in ten minutes" >&2
    sleep 600
  fi
done
