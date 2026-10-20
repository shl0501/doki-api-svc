"""MY 탭 출석 보상(2026-10-21, `services.credit.attendance`).

보려는 것: 1일차, 연속, 끊기면 1일차, 7일차 다음은 1일차, 같은 날 두 번은 already, 게스트·꺼짐 403,
만료 없는 무상 lot, 한국 자정 경계.
"""

from datetime import date, datetime, timedelta, timezone

from sqlalchemy import select

from app.models.credit.credit_history import CreditHistory
from app.models.credit.credit_lot import CreditLot
from app.models.member.member import Member
from app.models.member.member_attendance import MemberAttendance
from app.services.auth import create_access_token
from app.services.credit import attendance, get_balance
from tests.app_settings_seed import set_app_setting

PATH = "/api/v1/members/me/attendance"
REWARDS = [10, 10, 20, 20, 30, 30, 50]


def _auth(member_id: int = 1) -> dict[str, str]:
    return {"Authorization": f"Bearer {create_access_token(member_id)}"}


async def _member(db, *, status: str = "active") -> None:
    db.add(Member(id=1, status=status))
    await db.commit()


async def _attended(db, days_ago: int, day_index: int) -> None:
    """지난 출석 줄을 넣는다(한국 날짜 기준)."""
    day = attendance.kst_today() - timedelta(days=days_ago)
    db.add(
        MemberAttendance(
            member_id=1, attend_date=day, day_index=day_index, granted=REWARDS[day_index - 1]
        )
    )
    await db.commit()


async def test_first_day(client, db):
    await _member(db)

    before = (await client.get(PATH, headers=_auth())).json()
    assert before == {
        "enabled": True,
        "rewards": REWARDS,
        "checked_today": False,
        "today_day": 1,
        "today_reward": 10,
        "streak": 0,
        "credit_balance": 0,
    }

    checked = await client.post(PATH, headers=_auth())
    assert checked.status_code == 200
    assert checked.json() == {
        "granted": 10,
        "day": 1,
        "streak": 1,
        "checked_today": True,
        "already": False,
        "credit_balance": 10,
    }

    after = (await client.get(PATH, headers=_auth())).json()
    assert after["checked_today"] is True
    assert (after["today_day"], after["today_reward"], after["streak"]) == (1, 10, 1)

    history = await db.scalar(select(CreditHistory).where(CreditHistory.member_id == 1))
    assert history.idempotency_key == f"attendance:{attendance.kst_today().isoformat()}"
    assert history.reason == "출석 보상 1일차"
    assert (history.free_amount, history.paid_amount) == (10, 0)


async def test_consecutive_days_move_to_the_next_reward(client, db):
    await _member(db)
    await _attended(db, 2, 1)
    await _attended(db, 1, 2)

    status = (await client.get(PATH, headers=_auth())).json()
    assert (status["today_day"], status["today_reward"], status["streak"]) == (3, 20, 2)

    checked = (await client.post(PATH, headers=_auth())).json()
    assert (checked["granted"], checked["day"], checked["streak"]) == (20, 3, 3)


async def test_a_gap_resets_to_day_one(client, db):
    await _member(db)
    await _attended(db, 2, 4)

    status = (await client.get(PATH, headers=_auth())).json()
    assert (status["today_day"], status["today_reward"], status["streak"]) == (1, 10, 0)
    checked = (await client.post(PATH, headers=_auth())).json()
    assert (checked["granted"], checked["day"], checked["streak"]) == (10, 1, 1)


async def test_after_day_seven_starts_over(client, db):
    await _member(db)
    await _attended(db, 1, 7)

    status = (await client.get(PATH, headers=_auth())).json()
    assert (status["today_day"], status["streak"]) == (1, 0)
    checked = (await client.post(PATH, headers=_auth())).json()
    assert (checked["granted"], checked["day"]) == (10, 1)


async def test_day_seven_pays_the_last_reward(client, db):
    await _member(db)
    await _attended(db, 1, 6)
    checked = (await client.post(PATH, headers=_auth())).json()
    assert (checked["granted"], checked["day"], checked["streak"]) == (50, 7, 7)


async def test_second_check_in_the_same_day_grants_nothing(client, db):
    await _member(db)
    await client.post(PATH, headers=_auth())

    again = await client.post(PATH, headers=_auth())
    assert again.status_code == 200
    assert again.json() == {
        "granted": 0,
        "day": 1,
        "streak": 1,
        "checked_today": True,
        "already": True,
        "credit_balance": 10,
    }
    assert len(list(await db.scalars(select(MemberAttendance)))) == 1


async def test_guest_cannot_attend(client, db):
    await _member(db, status="guest")
    for method in (client.get, client.post):
        response = await method(PATH, headers=_auth())
        assert response.status_code == 403
        assert response.json()["detail"] == {"code": "GUEST_NOT_ALLOWED"}


async def test_disabled_attendance(client, db):
    await _member(db)
    await set_app_setting(db, "promo.attendance.enabled", "false")
    await db.commit()

    assert (await client.get(PATH, headers=_auth())).json()["enabled"] is False
    response = await client.post(PATH, headers=_auth())
    assert response.status_code == 403
    assert response.json()["detail"] == {"code": "ATTENDANCE_DISABLED"}
    assert (await get_balance(db, 1))[0] == 0


async def test_attendance_credits_never_expire(client, db):
    """다른 무상 크레딧의 유효기간 설정이 있어도 출석 크레딧은 만료가 없다."""
    await _member(db)
    await set_app_setting(db, "credit.bonus_expire_days", "30")
    await db.commit()

    await client.post(PATH, headers=_auth())
    lot = await db.scalar(select(CreditLot))
    assert lot.credit_type == "free"
    assert lot.expires_at is None


async def test_day_boundary_is_korean_midnight(db):
    await _member(db)
    # 한국 10/21 23:59 와 10/22 00:00 은 다른 날이다.
    late = datetime(2026, 10, 21, 14, 59, tzinfo=timezone.utc)
    midnight = datetime(2026, 10, 21, 15, 0, tzinfo=timezone.utc)
    assert attendance.kst_today(late) == date(2026, 10, 21)
    assert attendance.kst_today(midnight) == date(2026, 10, 22)

    first = await attendance.check_in(db, member_id=1, now=late)
    second = await attendance.check_in(db, member_id=1, now=midnight)
    assert (first.day, second.day) == (1, 2)
    assert second.already is False
