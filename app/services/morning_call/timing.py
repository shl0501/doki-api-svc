from datetime import datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from sqlalchemy import func, select

UTC = timezone.utc


def utc(value: datetime) -> datetime:
    # SQLite는 timezone 컬럼도 naive로 돌려준다. 운영 저장값은 UTC instant다.
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


async def database_now(db) -> datetime:
    if db.get_bind().dialect.name == "postgresql":
        return utc(await db.scalar(select(func.clock_timestamp())))
    return datetime.now(UTC)


def next_fire(
    *, minute_of_day: int, timezone_name: str, weekdays_mask: int, after: datetime
) -> datetime:
    """after 다음 현지 반복 시각. DST gap은 건너뛰고 fold는 첫 시각만 쓴다."""
    zone = ZoneInfo(timezone_name)
    after = utc(after)
    first = after.astimezone(zone).date()
    for offset in range(15):
        day = first + timedelta(days=offset)
        if not weekdays_mask & (1 << day.weekday()):
            continue
        wall = datetime.combine(day, time(minute_of_day // 60, minute_of_day % 60))
        candidate = wall.replace(tzinfo=zone, fold=0).astimezone(UTC)
        if candidate.astimezone(zone).replace(tzinfo=None) != wall:
            continue
        if candidate > after:
            return candidate
    raise ValueError("no next morning call within two weeks")
