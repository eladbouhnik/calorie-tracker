from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone


@dataclass(frozen=True)
class HalaviStatus:
    can_eat_dairy: bool
    elapsed: timedelta | None
    remaining: timedelta | None
    message: str


def get_halavi_status(
    latest_meat_at: datetime | None,
    now: datetime | None = None,
    wait_hours: int = 6,
) -> HalaviStatus:
    if latest_meat_at is None:
        return HalaviStatus(
            can_eat_dairy=True,
            elapsed=None,
            remaining=None,
            message="אין ארוחת בשר מאושרת — ניתן לאכול חלבי.",
        )

    current = now or datetime.now(timezone.utc)
    if latest_meat_at.tzinfo is None:
        latest_meat_at = latest_meat_at.replace(tzinfo=timezone.utc)
    if current.tzinfo is None:
        current = current.replace(tzinfo=timezone.utc)

    elapsed = current - latest_meat_at
    wait_time = timedelta(hours=wait_hours)
    if elapsed >= wait_time:
        return HalaviStatus(
            can_eat_dairy=True,
            elapsed=elapsed,
            remaining=timedelta(0),
            message="כן, ניתן לאכול חלבי. עברו יותר מ-6 שעות מאז ארוחת הבשר האחרונה.",
        )

    remaining = wait_time - elapsed
    hours, remainder = divmod(int(remaining.total_seconds()), 3600)
    minutes = remainder // 60
    return HalaviStatus(
        can_eat_dairy=False,
        elapsed=elapsed,
        remaining=remaining,
        message=f"עוד לא. המתן עוד {hours}ש׳ {minutes}ד׳ לפני חלבי.",
    )
