"""Week identity and status for CLI and scheduler consumers."""

from dataclasses import dataclass
from datetime import datetime
from uuid import UUID
from zoneinfo import ZoneInfo

from goulash.application.refresh import JobState

SCHEDULE_ZONE = ZoneInfo("Asia/Yekaterinburg")


@dataclass(frozen=True)
class WeeklyStatus:
    id: UUID
    run_key: str
    state: JobState
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None
    summary: dict | None


def week_key(now: datetime) -> str:
    year, week, _ = now.astimezone(SCHEDULE_ZONE).isocalendar()
    return f"{year}-W{week:02d}"
