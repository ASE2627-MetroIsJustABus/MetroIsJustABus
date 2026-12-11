"""A-09 history retention, as shown to staff history queries (FR-104, MET-81).

Closed operational history is kept 12 months after closure (A-09). Nothing expires automatically yet, so a query
whose period starts earlier still returns everything retained; the answer carries a notice header instead.
"""

from datetime import datetime, timedelta

CLOSED_HISTORY_RETENTION = timedelta(days=365)  # "12 months" of A-09, counted as 365 days
RETENTION_NOTICE_HEADER = "X-Retention-Notice"
RETENTION_NOTICE = (
    "A-09: closed operational history is kept 12 months after closure; "
    "this period starts earlier, so older records may be missing."
)


def retention_notice(period_start: datetime | None, now: datetime) -> str | None:
    """The notice text when the requested period starts before the retention window, else None."""
    if period_start is None or period_start >= now - CLOSED_HISTORY_RETENTION:
        return None
    return RETENTION_NOTICE
