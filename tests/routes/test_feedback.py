"""앱 안 피드백 보상(2026-10-23, `services.credit.feedback`).

보려는 것: 처음 한 번 보상, 두 번째는 already, 별점 범위, 게스트·꺼짐·자격 없음 403, 보상 0 이면 저장만,
만료 없는 무상 lot.
"""

import uuid

from sqlalchemy import select

from app.models.credit.credit_history import CreditHistory
from app.models.credit.credit_lot import CreditLot
from app.models.member.member import Member
from app.models.member.member_feedback import MemberFeedback
from app.models.member.member_stage_settlement import MemberStageSettlement
from app.models.character.character import Character
from app.services.auth import create_access_token
from app.services.credit import get_balance
from tests.app_settings_seed import set_app_setting

PATH = "/api/v1/members/me/feedback"


def _auth(member_id: int = 1) -> dict[str, str]:
    return {"Authorization": f"Bearer {create_access_token(member_id)}"}


async def _member(db, *, status: str = "active", settled: int = 2) -> None:
    db.add(Member(id=1, status=status))
    if settled:
        db.add(Character(id=1))
        for n in range(settled):
            db.add(MemberStageSettlement(
                member_id=1, character_id=1, stage_uid=uuid.uuid4(),
                run_id=f"run-feedback-{n}", outcome="FAIL" if n == 0 else "PASS",
            ))
    await db.commit()


async def test_feedback_prompt_requires_two_settled_calls(client, db):
    await _member(db, settled=0)
    assert (await client.get(PATH, headers=_auth())).json()["ask"] is False
    db.add(Character(id=1))
    db.add(MemberStageSettlement(
        member_id=1, character_id=1, stage_uid=uuid.uuid4(),
        run_id="run-first-failure", outcome="FAIL",
    ))
    await db.commit()
    assert (await client.get(PATH, headers=_auth())).json()["ask"] is False
    db.add(MemberStageSettlement(
        member_id=1, character_id=1, stage_uid=uuid.uuid4(),
        run_id="run-second-failure", outcome="FAIL",
    ))
    await db.commit()
    assert (await client.get(PATH, headers=_auth())).json()["ask"] is True


async def test_feedback_before_two_settled_calls_is_refused(client, db):
    """묻지 않는 회원이 API 를 바로 불러도 보상하지 않는다 — 자격은 묻기와 같다."""
    await _member(db, settled=0)
    for settled in (0, 1):
        if settled:
            db.add(Character(id=1))
            db.add(MemberStageSettlement(
                member_id=1, character_id=1, stage_uid=uuid.uuid4(),
                run_id="run-only-one", outcome="PASS",
            ))
            await db.commit()
        sent = await client.post(PATH, headers=_auth(), json={"rating": 5})
        assert sent.status_code == 403
        assert sent.json()["detail"] == {"code": "FEEDBACK_NOT_ELIGIBLE"}

    assert await db.scalar(select(MemberFeedback)) is None
    assert await db.scalar(select(CreditHistory)) is None
    assert (await get_balance(db, 1))[0] == 0
    assert (await client.get(PATH, headers=_auth())).json()["submitted"] is False


async def test_first_feedback_is_rewarded_once(client, db):
    await _member(db)

    before = (await client.get(PATH, headers=_auth())).json()
    assert before == {"enabled": True, "reward": 30, "submitted": False, "ask": True}

    sent = await client.post(
        PATH,
        headers=_auth(),
        json={"rating": 5, "comment": "  재밌어요 ", "platform": "android", "locale": "ko"},
    )
    assert sent.status_code == 200
    assert sent.json() == {"granted": 30, "already": False, "credit_balance": 30}

    row = await db.scalar(select(MemberFeedback))
    assert (row.rating, row.comment, row.platform, row.locale, row.granted) == (
        5,
        "재밌어요",
        "android",
        "ko",
        30,
    )
    history = await db.scalar(select(CreditHistory).where(CreditHistory.member_id == 1))
    assert history.idempotency_key == "feedback:reward"
    assert (history.free_amount, history.paid_amount) == (30, 0)

    after = (await client.get(PATH, headers=_auth())).json()
    assert after["submitted"] is True

    again = await client.post(PATH, headers=_auth(), json={"rating": 1})
    assert again.json() == {"granted": 0, "already": True, "credit_balance": 30}
    rows = list(await db.scalars(select(MemberFeedback)))
    assert len(rows) == 1 and rows[0].rating == 5


async def test_rating_must_be_one_to_five(client, db):
    await _member(db)
    for rating in (0, 6):
        response = await client.post(PATH, headers=_auth(), json={"rating": rating})
        assert response.status_code == 422


async def test_guest_cannot_send_feedback(client, db):
    await _member(db, status="guest")
    assert (await client.get(PATH, headers=_auth())).status_code == 403
    response = await client.post(PATH, headers=_auth(), json={"rating": 4})
    assert response.status_code == 403
    assert response.json()["detail"] == {"code": "GUEST_NOT_ALLOWED"}


async def test_disabled_feedback(client, db):
    await _member(db)
    await set_app_setting(db, "promo.feedback.enabled", "false")
    await db.commit()

    assert (await client.get(PATH, headers=_auth())).json()["enabled"] is False
    response = await client.post(PATH, headers=_auth(), json={"rating": 4})
    assert response.status_code == 403
    assert response.json()["detail"] == {"code": "FEEDBACK_DISABLED"}
    assert (await get_balance(db, 1))[0] == 0


async def test_zero_reward_stores_without_granting(client, db):
    await _member(db)
    await set_app_setting(db, "promo.feedback.reward", "0")
    await db.commit()

    sent = (await client.post(PATH, headers=_auth(), json={"rating": 3})).json()
    assert sent == {"granted": 0, "already": False, "credit_balance": 0}
    assert (await db.scalar(select(MemberFeedback))).granted == 0
    assert await db.scalar(select(CreditHistory)) is None


async def test_feedback_credits_never_expire(client, db):
    await _member(db)
    await set_app_setting(db, "credit.bonus_expire_days", "30")
    await db.commit()

    await client.post(PATH, headers=_auth(), json={"rating": 4})
    lot = await db.scalar(select(CreditLot))
    assert lot.credit_type == "free"
    assert lot.expires_at is None


async def test_dismissed_feedback_asks_again_after_days_up_to_three_times(client, db):
    """닫으면 3일 뒤 다시, 세 번 닫으면 그만. 시각은 서비스에 직접 넘겨 본다."""
    from datetime import datetime, timedelta, timezone

    from app.models.member.member_feedback import MemberFeedbackPrompt
    from app.services.credit import feedback

    await _member(db)
    start = datetime(2026, 10, 24, tzinfo=timezone.utc)

    closed = await client.post(f"{PATH}/dismiss", headers=_auth())
    assert closed.status_code == 200
    assert closed.json()["ask"] is False
    prompt = await db.get(MemberFeedbackPrompt, 1)
    await db.refresh(prompt)
    assert prompt.dismissed == 1

    # 닫은 시각을 고정해 날짜 경계를 본다.
    prompt.last_dismissed_at = start
    await db.commit()
    soon = await feedback.read_status(db, member_id=1, now=start + timedelta(days=2, hours=23))
    assert soon.ask is False
    later = await feedback.read_status(db, member_id=1, now=start + timedelta(days=3))
    assert later.ask is True

    for _ in range(2):
        await feedback.dismiss(db, member_id=1, now=start)
    await db.commit()
    much_later = await feedback.read_status(db, member_id=1, now=start + timedelta(days=365))
    assert much_later.ask is False


async def test_answered_feedback_is_never_asked_again(client, db):
    await _member(db)
    await client.post(PATH, headers=_auth(), json={"rating": 2})
    view = (await client.get(PATH, headers=_auth())).json()
    assert (view["submitted"], view["ask"]) == (True, False)


async def test_guest_cannot_dismiss(client, db):
    await _member(db, status="guest")
    closed = await client.post(f"{PATH}/dismiss", headers=_auth())
    assert closed.status_code == 403
