"""MY 탭 출석 보상(2026-10-21 대표 확정, 마이그레이션 147).

하루(한국 자정 기준) 한 번 출석하면 7일 보상표(`promo.attendance.rewards`)의 그날 칸만큼 무상
크레딧을 준다. 연속이 끊기면 1일차로, 7일차를 받은 다음 날도 1일차로 돌아간다. 게스트는 받지
않는다. 스위치는 `promo.attendance.enabled`.

**만료가 없다.** 다른 무상 크레딧(`credit.bonus_expire_days`)과 달리 기한을 붙이지 않는다고
제품이 확정했다 — 그래서 그 설정을 읽지 않고 `bonus_expire_days=0`(무기한)을 명시한다.

같은 날 두 번은 `member_attendance` 의 `(member_id, attend_date)` 유일 제약과 원장 키
`attendance:{YYYY-MM-DD}` 가 막는다. 지갑 행을 먼저 잠가 같은 회원의 출석을 줄 세운다.

`streak`(연속 일수)는 보상표 칸과 같은 축으로 센다 — 7일차 다음 날 1일차로 돌아가면 연속도
1 부터다. 출석했으면 오늘 칸, 아직이면 오늘로 이어질 직전 칸(끊겼거나 7일차를 마쳤으면 0)이다.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.errors import Forbidden
from app.models.member.member_attendance import MemberAttendance
from app.services import app_settings
from app.services.credit.ledger import _locked_user_credit, grant_credits

KST = ZoneInfo("Asia/Seoul")
TX_BONUS = "보너스"
REFERENCE_TYPE = "member_attendance"
DAYS = 7


class AttendanceDisabled(Forbidden):
    """스위치가 꺼졌거나 보상표를 못 읽는다. 403 `{code}`."""

    code = "ATTENDANCE_DISABLED"
    detail_form = "object"


@dataclass(frozen=True)
class AttendanceStatus:
    enabled: bool
    rewards: tuple[int, ...]
    checked_today: bool
    today_day: int
    today_reward: int
    streak: int


@dataclass(frozen=True)
class AttendanceResult:
    granted: int
    day: int
    streak: int
    already: bool


def kst_today(now: datetime | None = None) -> date:
    moment = now or datetime.now(timezone.utc)
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment.astimezone(KST).date()


async def _settings(db: AsyncSession) -> tuple[bool, tuple[int, ...]]:
    """(켜짐, 보상표). 행이 없거나 틀리면 꺼짐 — 코드가 보상을 지어내지 않는다."""
    try:
        enabled = await app_settings.read_in_transaction(db, app_settings.ATTENDANCE_ENABLED)
        rewards = await app_settings.read_in_transaction(db, app_settings.ATTENDANCE_REWARDS)
    except app_settings.AppSettingError:
        return False, ()
    return enabled, rewards


async def _row(db: AsyncSession, member_id: int, day: date) -> MemberAttendance | None:
    return await db.scalar(
        select(MemberAttendance).where(
            MemberAttendance.member_id == member_id, MemberAttendance.attend_date == day
        )
    )


def _next_day(yesterday: MemberAttendance | None) -> int:
    """어제 기록이 있고 그 칸이 7 미만이면 +1, 아니면 1."""
    if yesterday is not None and yesterday.day_index < DAYS:
        return yesterday.day_index + 1
    return 1


async def read_status(
    db: AsyncSession, *, member_id: int, now: datetime | None = None
) -> AttendanceStatus:
    enabled, rewards = await _settings(db)
    today = kst_today(now)
    row = await _row(db, member_id, today)
    if row is not None:
        day = row.day_index
        reward = row.granted
        return AttendanceStatus(enabled, rewards, True, day, reward, day)
    day = _next_day(await _row(db, member_id, today - timedelta(days=1)))
    reward = rewards[day - 1] if rewards else 0
    return AttendanceStatus(enabled, rewards, False, day, reward, day - 1)


async def check_in(
    db: AsyncSession, *, member_id: int, now: datetime | None = None
) -> AttendanceResult:
    """오늘 출석. 이미 했으면 `already=True, granted=0`. 커밋은 부른 쪽이 한다."""
    enabled, rewards = await _settings(db)
    if not enabled or not rewards:
        raise AttendanceDisabled()
    # 같은 회원의 출석을 지갑 행 잠금으로 줄 세운다(SQLite 테스트는 직렬이라 무시된다).
    await _locked_user_credit(db, member_id)
    today = kst_today(now)
    existing = await _row(db, member_id, today)
    if existing is not None:
        return AttendanceResult(0, existing.day_index, existing.day_index, True)

    day = _next_day(await _row(db, member_id, today - timedelta(days=1)))
    amount = rewards[day - 1]
    try:
        async with db.begin_nested():
            row = MemberAttendance(
                member_id=member_id, attend_date=today, day_index=day, granted=amount
            )
            db.add(row)
            await db.flush()
            await grant_credits(
                db,
                member_id=member_id,
                paid=0,
                bonus=amount,
                transaction_type=TX_BONUS,
                # 만료 없음 — `credit.bonus_expire_days` 를 읽지 않는다(모듈 설명).
                bonus_expire_days=0,
                reason=f"출석 보상 {day}일차",
                reference_type=REFERENCE_TYPE,
                reference_id=row.id,
                idempotency_key=f"attendance:{today.isoformat()}",
            )
    except IntegrityError:
        # 잠금을 뚫고 같은 날 출석이 먼저 들어왔다 — 그쪽 결과를 돌려준다.
        existing = await _row(db, member_id, today)
        if existing is None:  # pragma: no cover — 유일 제약이 있는 한 도달하지 않는다
            raise
        return AttendanceResult(0, existing.day_index, existing.day_index, True)
    return AttendanceResult(amount, day, day, False)
