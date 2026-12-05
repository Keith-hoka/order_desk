"""Whether the database dumps keep coming and keep leaving the machine, read
off the folder the backup and offsite services share
(deploy/compose.prod.yml). The limits are the ones those services' own health
checks use."""

from __future__ import annotations

import time
from datetime import timedelta
from pathlib import Path

DUMP_MAX_AGE = timedelta(hours=26)
OFFSITE_MAX_AGE = timedelta(hours=3)


class BackupStale(Exception):
    """No dump was finished in the last 26 hours: the daily backup is not running."""


class OffsiteStale(Exception):
    """No copy of the dumps off the machine has worked in the last three hours."""


def _older_than(written: float, limit: timedelta) -> bool:
    return time.time() - written > limit.total_seconds()


def dump_is_recent(folder: str) -> None:
    written = [dump.stat().st_mtime for dump in Path(folder).glob("order_desk-*.dump")]
    if not written or _older_than(max(written), DUMP_MAX_AGE):
        raise BackupStale


def offsite_is_recent(folder: str) -> None:
    """The offsite service touches .offsite-ok after each copy that worked."""
    marker = Path(folder) / ".offsite-ok"
    if not marker.exists() or _older_than(marker.stat().st_mtime, OFFSITE_MAX_AGE):
        raise OffsiteStale
