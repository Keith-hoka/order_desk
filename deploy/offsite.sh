#!/bin/sh
# Runs in the offsite service: copy every finished dump to BACKUP_REMOTE once
# an hour. A copy never deletes anything at the far end; how long dumps are
# kept there is set there (a bucket lifecycle rule). .offsite-ok is touched
# after each copy that worked, and the health check reads its age.
set -eu
: "${BACKUP_REMOTE:?set BACKUP_REMOTE in deploy/.env, e.g. offsite:my-bucket/order-desk}"
while true; do
  if rclone copy /backups "$BACKUP_REMOTE" --include 'order_desk-*.dump'; then
    touch /backups/.offsite-ok
    echo "dumps copied to $BACKUP_REMOTE"
    sleep "${OFFSITE_EVERY_SECONDS:-3600}"
  else
    echo "copy to $BACKUP_REMOTE failed; trying again in ten minutes" >&2
    sleep 600
  fi
done
