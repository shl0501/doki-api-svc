"""이용권과 지갑의 분리, 동의 없는 과금 차단, 시간 경계·재시도 회귀."""
from datetime import datetime, timedelta, timezone

import pytest
from fastapi import HTTPException
from sqlalchemy import func, select

from app.config import get_settings
from app.models.credit.call_allowance import CallAllowanceDebit, CallCreditConsent, MemberCallAllowance
from app.models.chatting.video_chatting import VideoChatting
from app.models.credit.credit_history import CreditHistory
from app.services.credit import call_allowance, call_billing
from tests.routes.test_call_credit import _auth, _balance, _expire, _prices, _seed, _start, _tick

@pytest.fixture(autouse=True)
def enable_subscription_allowance(monkeypatch):
    monkeypatch.setattr(get_settings(), "subscription_allowance_enabled", True)


NOW = datetime(2026, 11, 3, 3, tzinfo=timezone.utc)


async def _subscribe(db, *, seconds=180, now=None):
    now = now or datetime.now(timezone.utc)
    db.add(MemberCallAllowance(member_id=1, plan_code="daily", period_reference="verified-test-period-1",
                               daily_seconds=seconds, valid_from=now - timedelta(days=1),
                               valid_until=now + timedelta(days=30)))
    await db.commit()


async def test_free_minutes_do_not_spend_wallet_and_repeat_tick_is_idempotent(client, db):
    await _seed(db, stage=3, credits=100)
    await _prices(db)
    await _subscribe(db)
    started = await _start(client)
    assert started.status_code == 201, started.text
    body = started.json()
    assert body["billing"]["funding_source"] == "subscription"
    assert body["billing"]["allowance_remaining_seconds"] == 120
    assert body["billing"]["charged_credits"] == 0
    assert body["billing"]["billed_minutes"] == 0
    assert body["billing"]["per_minute"] == 30  # 기존 앱도 tick을 계속해야 한다.
    for _ in range(3):
        tick = await _tick(client, body["call_id"])
        assert tick.status_code == 200
        assert tick.json()["allowance_remaining_seconds"] == 120
    assert await _balance(db) == 100
    assert await db.scalar(select(func.count()).select_from(CallAllowanceDebit)) == 1
    assert await db.scalar(select(func.count()).select_from(CreditHistory).where(CreditHistory.change_amount < 0)) == 0


async def test_exhausted_quota_requires_explicit_price_consent(client, db):
    await _seed(db, stage=3, credits=100)
    await _prices(db)
    await _subscribe(db, seconds=60)
    call_id = (await _start(client)).json()["call_id"]
    await _expire(db, call_id)
    response = await _tick(client, call_id)
    assert response.status_code == 402
    assert response.json()["detail"]["code"] == "CALL_CREDIT_CONSENT_REQUIRED"
    assert await _balance(db) == 100
    wrong = await client.post(f"/api/v1/calls/{call_id}/tick", headers=_auth(), json={"credit_consent_per_minute": 10})
    assert wrong.status_code == 409
    paid = await client.post(f"/api/v1/calls/{call_id}/tick", headers=_auth(), json={"credit_consent_per_minute": 30})
    assert paid.status_code == 200, paid.text
    assert paid.json()["funding_source"] == "credits"
    assert paid.json()["charged_credits"] == 30
    assert await _balance(db) == 70
    assert (await _tick(client, call_id)).json()["charged_credits"] == 0
    assert await _balance(db) == 70
    # 변경된 단가에는 이전 동의를 재사용하지 않는다.
    await _expire(db, call_id)
    await _prices(db, per_minute="40")
    assert (await _tick(client, call_id)).json()["detail"]["code"] == "CALL_CREDIT_CONSENT_REQUIRED"
    assert await _balance(db) == 70


async def test_free_allowance_works_without_any_credits(client, db):
    await _seed(db, stage=3)
    await _prices(db)
    await _subscribe(db)
    assert (await _start(client)).status_code == 201
    assert await _balance(db) == 0


async def test_stage_challenge_still_spends_credits(client, db):
    await _seed(db, stage=0, credits=100)
    await _prices(db)
    await _subscribe(db)
    assert (await _start(client)).status_code == 201
    assert await _balance(db) == 70
    assert await db.scalar(select(func.count()).select_from(CallAllowanceDebit)) == 0


async def test_status_requires_auth_and_is_read_only(client, db):
    await _seed(db, stage=3)
    await _subscribe(db)
    assert (await client.get('/api/v1/members/me/call-allowance')).status_code == 401
    response = await client.get('/api/v1/members/me/call-allowance', headers=_auth())
    assert response.status_code == 200
    assert response.json()["remaining_seconds"] == 180
    assert response.json()["active"] is True
    assert await db.scalar(select(func.count()).select_from(CallAllowanceDebit)) == 0


async def _call_at(db, now, *, quota=180):
    await _seed(db, stage=3, credits=100)
    await _prices(db)
    await _subscribe(db, seconds=quota, now=now)
    call = VideoChatting(member_id=1, member_character_id=1, character_id=1, status="active", started_at=now)
    db.add(call)
    await db.flush()
    return call


async def test_midnight_clips_reservation_and_next_day_resets_without_rollover(db):
    now = datetime(2026, 11, 3, 14, 59, 40, tzinfo=timezone.utc)  # KST 23:59:40
    call = await _call_at(db, now)
    first = await call_billing.ensure_minute_paid(db, call_id=call.id, member_id=1, now=now)
    assert first.billed_until == now + timedelta(seconds=20)
    assert first.allowance_remaining_seconds == 160
    second = await call_billing.ensure_minute_paid(db, call_id=call.id, member_id=1, now=first.billed_until)
    assert second.allowance_remaining_seconds == 120  # 180 - 60, 어제 남은 시간은 이월 안 됨
    assert await _balance(db) == 100


async def test_subscription_expiry_and_revocation_never_silently_charge(db):
    call = await _call_at(db, NOW)
    row = await db.get(MemberCallAllowance, 1)
    row.valid_until = NOW + timedelta(seconds=20)
    first = await call_billing.ensure_minute_paid(db, call_id=call.id, member_id=1, now=NOW)
    assert first.billed_until == call_allowance.aware(row.valid_until)
    with pytest.raises(HTTPException) as exc:
        await call_billing.ensure_minute_paid(db, call_id=call.id, member_id=1, now=row.valid_until)
    assert exc.value.detail["code"] == "CALL_CREDIT_CONSENT_REQUIRED"
    # 아직 예약 시간이 남아 있어도 구독이 회수되면 다음 턴을 공짜로 통과시키지 않는다.
    row.valid_until = NOW + timedelta(days=1)
    row.revoked_at = NOW + timedelta(seconds=1)
    with pytest.raises(HTTPException) as exc:
        await call_billing.ensure_minute_paid(db, call_id=call.id, member_id=1, now=NOW + timedelta(seconds=2))
    assert exc.value.detail["code"] == "CALL_CREDIT_CONSENT_REQUIRED"
    assert await _balance(db) == 100


async def test_different_calls_share_quota_and_renewal_does_not_reset_day(db):
    first_call = await _call_at(db, NOW, quota=60)
    await call_billing.ensure_minute_paid(db, call_id=first_call.id, member_id=1, now=NOW)
    other = VideoChatting(member_id=1, member_character_id=1, character_id=1, status="active", started_at=NOW)
    db.add(other)
    await db.flush()
    row = await db.get(MemberCallAllowance, 1)
    row.period_reference = 'verified-renewal-2'
    await db.flush()
    with pytest.raises(HTTPException) as exc:
        await call_billing.ensure_minute_paid(db, call_id=other.id, member_id=1, now=NOW)
    assert exc.value.detail["code"] == "CALL_CREDIT_CONSENT_REQUIRED"
    assert await _balance(db) == 100


async def test_rollback_restores_allowance_and_call_window(db):
    call = await _call_at(db, NOW)
    call_id = call.id
    await db.commit()
    await call_billing.ensure_minute_paid(db, call_id=call_id, member_id=1, now=NOW)
    await db.rollback()
    assert await db.scalar(select(func.count()).select_from(CallAllowanceDebit)) == 0
    assert (await db.get(VideoChatting, call_id)).billed_until is None


async def test_turn_guard_cannot_bypass_credit_consent(client, db):
    await _seed(db, stage=3, credits=100)
    await _prices(db)
    await _subscribe(db, seconds=60)
    call_id = (await _start(client)).json()["call_id"]
    await _expire(db, call_id)
    with pytest.raises(HTTPException) as exc:
        await call_billing.guard_call_turn(db, member_id=1, character_id=1)
    assert exc.value.detail["code"] == "CALL_CREDIT_CONSENT_REQUIRED"
    assert await _balance(db) == 100


async def test_other_member_cannot_spend_allowance_or_consent(db):
    call = await _call_at(db, NOW)
    with pytest.raises(call_billing.CallBillingError) as exc:
        await call_billing.ensure_minute_paid(db, call_id=call.id, member_id=2, now=NOW, accepted_credit_price=30)
    assert exc.value.status_code == 404
    assert await db.scalar(select(func.count()).select_from(CallCreditConsent)) == 0
    assert await db.scalar(select(func.count()).select_from(CallAllowanceDebit)) == 0


async def test_sales_switch_off_keeps_non_subscriber_billing_unchanged(client, db, monkeypatch):
    """판매 입구 스위치를 내려도 구독한 적 없는 회원의 통화 과금은 그대로다."""
    await _seed(db, stage=3, credits=100)
    await _prices(db)
    monkeypatch.setattr(get_settings(), "subscription_allowance_enabled", False)
    started = await _start(client)
    assert started.status_code == 201
    assert started.json()["billing"]["funding_source"] == "credits"
    assert await _balance(db) == 70
    assert (await _tick(client, started.json()["call_id"])).status_code == 200
    assert await _balance(db) == 70
    response = await client.get("/api/v1/members/me/call-allowance", headers=_auth())
    assert response.status_code == 200
    assert response.json()["active"] is False


async def test_sales_switch_off_still_honours_paid_allowance(client, db, monkeypatch):
    """스위치는 새 판매 입구만 닫는다. 결제된 구독의 하루 통화는 계속 무료다."""
    await _seed(db, stage=3, credits=100)
    await _prices(db)
    await _subscribe(db)
    monkeypatch.setattr(get_settings(), "subscription_allowance_enabled", False)
    started = await _start(client)
    assert started.status_code == 201, started.text
    assert started.json()["billing"]["funding_source"] == "subscription"
    assert await _balance(db) == 100


async def test_sales_switch_off_never_charges_former_subscriber_without_consent(client, db, monkeypatch):
    """구독했던 회원은 스위치를 내려도 동의 없이 크레딧으로 넘어가지 않는다(F28 4절 ①)."""
    await _seed(db, stage=3, credits=100)
    await _prices(db)
    await _subscribe(db)
    row = await db.get(MemberCallAllowance, 1)
    row.revoked_at = datetime.now(timezone.utc)
    await db.commit()
    monkeypatch.setattr(get_settings(), "subscription_allowance_enabled", False)
    started = await _start(client)
    assert started.status_code == 402, started.text
    assert started.json()["detail"]["code"] == "CALL_CREDIT_CONSENT_REQUIRED"
    assert await _balance(db) == 100


async def test_message_quota_shared_and_failed_reply_restores_quota(db):
    from app.services.credit import chat_billing
    from app.models.credit.call_allowance import MessageAllowanceDebit
    from tests.routes.test_chat_message_credit import _seed as seed_chat
    await seed_chat(db, credits=100)
    await _subscribe(db)
    row = await call_allowance.entitlement(db, 1)
    row.daily_messages = 1
    await db.commit()
    assert await chat_billing.charge_message(db, member_id=1, key="chat-message:first") == 0
    await db.commit()
    assert await chat_billing.charge_message(db, member_id=1, key="chat-message:first") == 0
    assert await chat_billing.charge_message(db, member_id=1, key="chat-message:second") == 10
    await db.commit()
    assert await _balance(db) == 90
    assert await chat_billing.refund_message(db, key="chat-message:first") == 0
    await db.commit()
    assert await chat_billing.charge_message(db, member_id=1, key="chat-message:third") == 0
    await db.commit()
    assert await _balance(db) == 90
    assert (await db.get(MessageAllowanceDebit, "chat-message:first")).refunded is True


async def test_message_quota_rolls_back_and_old_day_refund_does_not_add_today(db):
    from app.models.credit.call_allowance import MessageAllowanceDebit
    await _seed(db, stage=3)
    await _subscribe(db, now=NOW)
    row = await call_allowance.entitlement(db, 1)
    row.daily_messages = 1
    await db.commit()
    assert await call_allowance.reserve_message(db, member_id=1, key="rollback", now=NOW)
    await db.rollback()
    assert await db.get(MessageAllowanceDebit, "rollback") is None
    assert await call_allowance.reserve_message(db, member_id=1, key="yesterday", now=NOW)
    await db.commit()
    assert await call_allowance.reserve_message(db, member_id=1, key="today", now=NOW + timedelta(days=1))
    await db.commit()
    assert await call_allowance.refund_message_allowance(db, key="yesterday")
    await db.commit()
    assert not await call_allowance.reserve_message(db, member_id=1, key="extra", now=NOW + timedelta(days=1))
