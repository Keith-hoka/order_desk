"""What the people reviewing had to do, week by week.

The honest measure of the system on a customer's real orders is not a
benchmark but how much of each approved order a person had to supply: lines
whose product they picked, fields they corrected, orders they approved as
they came. It is read off the audit trail and the items, so it costs nothing
to keep and cannot drift from what happened.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import timedelta

from order_desk.api.audit_log import AuditEvent
from order_desk.flywheel.corrections import apply_edits
from order_desk.review.priority import ReviewItem

FIGURES = ("orders", "untouched", "lines", "lines_picked", "fields_corrected", "unread")


def _week(event: AuditEvent) -> str:
    """The Monday of the event's week (UTC), as a date."""
    day = event.at.date()
    return (day - timedelta(days=day.weekday())).isoformat()


def weekly(events: list[AuditEvent], item: Callable[[str], ReviewItem | None]) -> list[dict]:
    """One row per week that had anything, newest first. An order counts
    once, in the week of its first approval; one deleted since is left out."""
    weeks: dict[str, dict] = {}
    seen: set[str] = set()
    for event in sorted(events, key=lambda e: e.at):
        if event.action == "item.extraction_failed":
            weeks.setdefault(_week(event), dict.fromkeys(FIGURES, 0))["unread"] += 1
            continue
        if event.action != "review.approved" or event.target in seen:
            continue
        seen.add(event.target)
        found = item(event.target)
        if found is None:
            continue
        row = weeks.setdefault(_week(event), dict.fromkeys(FIGURES, 0))
        picks = found.picks or {}
        picked = len(picks.get("lines") or {})
        row["orders"] += 1
        row["lines"] += len(apply_edits(found.extraction, found.edits)["line_items"])
        row["lines_picked"] += picked
        row["fields_corrected"] += len(found.edits)
        row["untouched"] += not (found.edits or picked or picks.get("customer"))
    return [{"week": week, **weeks[week]} for week in sorted(weeks, reverse=True)]
