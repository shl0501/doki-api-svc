"""통화 크레딧과 가입 보너스(2026-10-21, `services.credit.call_billing`·`signup_bonus`).

보려는 것:

- 가입 보너스: 소셜 로그인으로 새 회원이 생길 때만 한 번. 게스트·재로그인은 받지 않는다.
- 스테이지 도전: 새 통화 행을 만들 때만 받는다. 모자라면 402 이고 통화 행이 남지 않는다.
  이어하기·게스트·해외 무료는 받지 않는다. 답을 한 번도 받지 못하고 끝난 판의 값은 다음 통화
  시작 때 돌려준다(네트워크 오류 보호).
- 여자친구 통화: 시작에 첫 1분을 산다. 산 시간 안의 tick 은 그대로, 지나면 다음 1분을 산다.
  tick·턴·오프닝·reaction 은 모자라면 402.
- 가격 행이 0 이면 그 과금이 꺼진다.
"""

from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy import func, select

from app.api.routes import conversation_stream
from app.api.routes.conversation_stream import get_stream_member_id
from app.config import get_settings
from app.main import app
from app.models.character.character import Character
from app.models.character.character_stage import CharacterStage
from app.models.chatting.chat_stream_turn import ChatStreamTurn
from app.models.chatting.chatting_room import ChattingRoom
from app.models.chatting.video_chatting import VideoChatting
from app.models.credit.credit_history import CreditHistory
from app.models.member.member import Member
from app.models.member.member_character import MemberCharacter
from app.services.auth import create_access_token
from app.services.credit import call_billing, get_balance
from app.services.credit.ledger import grant_credits
from tests.app_settings_seed import set_app_setting

US = {"CloudFront-Viewer-Country": "US"}


def _auth(member_id: int = 1) -> dict[str, str]:
    return {"Authorization": f"Bearer {create_access_token(member_id)}"}


async def _prices(db, *, start: str = "30", per_minute: str = "30", bonus: str = "200") -> None:
    await set_app_setting(db, "price.call_credit_cost", start)
    await set_app_setting(db, "price.girlfriend_call_per_minute", per_minute)
    await set_app_setting(db, "promo.signup_bonus_credits", bonus)
    await db.commit()


async def _seed(
    db, *, stage: int = 0, credits: int = 0, status: str = "active", chat_enabled: bool = False
) -> None:
    """게이트 챕터 셋(턴 예산 10) + 여자친구 통화 챕터 하나(턴 예산 없음)."""
    db.add(Member(id=1, status=status))
    db.add(
        Character(
            id=1, name="Vivian", handle="vivian_ai", call_enabled=True, chat_enabled=chat_enabled
        )
    )
    await db.flush()
    db.add(MemberCharacter(id=1, member_id=1, character_id=1, cleared_stage_count=stage))
    db.add_all(
        [
            CharacterStage(
                character_id=1,
                stage_uid=uuid4(),
                stage_no=number,
                mode="MISSION" if number <= 3 else "FREE_CHAT",
                entry_relationship_stage="STRANGER",
                turn_limit=10 if number <= 3 else None,
            )
            for number in (1, 2, 3, 4)
        ]
    )
    await db.flush()
    if credits:
        await grant_credits(db, member_id=1, paid=credits, bonus=0)
    await db.commit()


async def _balance(db) -> int:
    return (await get_balance(db, 1))[0]


async def _calls(db) -> int:
    return await db.scalar(select(func.count()).select_from(VideoChatting))


async def _start(client, headers: dict | None = None):
    return await client.post("/api/v1/conversations/1/calls", headers={**_auth(), **(headers or {})})


async def _tick(client, call_id: int):
    return await client.post(f"/api/v1/calls/{call_id}/tick", headers=_auth())


async def _played(db, call_id: int) -> None:
    """이 통화에서 사용자 메시지 턴 하나가 답까지 완료된 것으로 만든다."""
    room = await db.scalar(select(ChattingRoom).where(ChattingRoom.member_id == 1))
    if room is None:
        room = ChattingRoom(member_character_id=1, member_id=1, character_id=1)
        db.add(room)
        await db.flush()
    db.add(
        ChatStreamTurn(
            member_id=1, character_id=1, chatting_room_id=room.id, video_chatting_id=call_id,
            client_message_id=f"played-{call_id}", user_message="안녕",
            operation_kind="message", status="completed",
        )
    )
    await db.commit()


async def _expire(db, call_id: int) -> None:
    """산 1분이 지난 것으로 만든다."""
    call = await db.get(VideoChatting, call_id)
    call.billed_until = datetime.now(timezone.utc) - timedelta(seconds=1)
    await db.commit()


# ── 가입 보너스 ───────────────────────────────────────────────────


@pytest.fixture
def fake_google(monkeypatch):
    async def _verify(_token):
        return {"sub": "google-sub-bonus", "email": "b@ex.com", "name": "보너스"}

    monkeypatch.setattr("app.api.routes.auth.verify_google_id_token", _verify)


async def test_signup_bonus_is_granted_once_to_a_new_member(client, db, fake_google):
    await _prices(db)

    first = await client.post("/api/v1/auth/google", json={"id_token": "x" * 20})
    assert first.json()["is_new_user"] is True
    member_id = first.json()["member"]["id"]
    assert (await get_balance(db, member_id)) == (200, 0, 200)

    # 같은 계정의 재로그인은 새 회원이 아니다 — 다시 주지 않는다.
    again = await client.post("/api/v1/auth/google", json={"id_token": "x" * 20})
    assert again.json()["is_new_user"] is False
    assert (await get_balance(db, member_id))[0] == 200
    history = list(
        await db.scalars(select(CreditHistory).where(CreditHistory.member_id == member_id))
    )
    assert [(h.idempotency_key, h.free_amount, h.transaction_type) for h in history] == [
        ("signup-bonus", 200, "보너스")
    ]


async def test_guest_gets_no_signup_bonus(client, db):
    await _prices(db)
    guest = await client.post("/api/v1/auth/guest", json={})
    assert guest.status_code == 200
    assert (await get_balance(db, guest.json()["member"]["id"]))[0] == 0


async def test_signup_bonus_zero_grants_nothing(client, db, fake_google):
    await _prices(db, bonus="0")
    first = await client.post("/api/v1/auth/google", json={"id_token": "x" * 20})
    assert (await get_balance(db, first.json()["member"]["id"]))[0] == 0


# ── 스테이지 도전 ─────────────────────────────────────────────────


async def test_stage_start_charges_the_challenge_price(client, db):
    await _seed(db, stage=0, credits=50)
    await _prices(db)

    started = await _start(client)
    assert started.status_code == 201, started.text
    body = started.json()
    assert body["billing"] is None
    assert await _balance(db) == 20
    keys = list(await db.scalars(select(CreditHistory.idempotency_key).where(CreditHistory.change_amount < 0)))
    assert keys == [f"call:{body['call_id']}:start"]


async def test_stage_start_without_enough_credit_is_402_and_creates_no_call(client, db):
    await _seed(db, stage=1, credits=10)
    await _prices(db)

    rejected = await _start(client)
    assert rejected.status_code == 402
    assert rejected.json() == {
        "detail": {
            "code": "INSUFFICIENT_CREDIT",
            "message": "크레딧이 부족합니다.",
            "required": 30,
            "available": 10,
        }
    }
    assert await _calls(db) == 0
    assert await _balance(db) == 10


async def test_resuming_a_stage_call_is_free(client, db):
    await _seed(db, stage=0, credits=60)
    await _prices(db)

    first = await _start(client)
    again = await _start(client)
    assert again.status_code == 201
    assert again.json()["call_id"] == first.json()["call_id"]
    assert await _balance(db) == 30
    assert await _calls(db) == 1


async def test_every_stage_retry_is_charged_again(client, db):
    """답을 받으며 플레이한 판을 실패·포기한 뒤 다시 도전하면 새 통화 행이 생기고 매번 도전 값을
    받는다."""
    await _seed(db, stage=0, credits=100)
    await _prices(db)

    first = await _start(client)
    assert first.status_code == 201
    await _played(db, first.json()["call_id"])
    # 포기(뒤로가기)한 판 → 재도전.
    abandoned = await client.post(f"/api/v1/calls/{first.json()['call_id']}/abandon", headers=_auth())
    assert abandoned.status_code == 204
    second = await _start(client)
    assert second.status_code == 201
    assert second.json()["call_id"] != first.json()["call_id"]
    assert second.json()["resumed"] is False
    await _played(db, second.json()["call_id"])

    # 판정에서 실패한 판(정산이 끝나 닫힘) → 재도전.
    failed = await db.get(VideoChatting, second.json()["call_id"])
    failed.status = "ended"
    failed.mission_cleared = False
    failed.ended_at = datetime.now(timezone.utc)
    await db.commit()
    third = await _start(client)
    assert third.status_code == 201
    assert third.json()["call_id"] not in {first.json()["call_id"], second.json()["call_id"]}

    assert await _balance(db) == 10
    keys = list(
        await db.scalars(
            select(CreditHistory.idempotency_key)
            .where(CreditHistory.change_amount < 0)
            .order_by(CreditHistory.id)
        )
    )
    assert keys == [f"call:{r.json()['call_id']}:start" for r in (first, second, third)]

    # 잔액이 모자라면 재도전도 402 이고 통화가 생기지 않는다.
    await _played(db, third.json()["call_id"])
    await client.post(f"/api/v1/calls/{third.json()['call_id']}/abandon", headers=_auth())
    rejected = await _start(client)
    assert rejected.status_code == 402
    assert await _calls(db) == 3


async def test_unplayed_stage_call_is_refunded_when_the_member_retries(client, db):
    """네트워크 오류로 답을 한 번도 못 받고 끝난 판은 다음 통화 시작 때 돌려준다 — 재도전이 두 번
    내는 일이 없다. 두 번 돌려주지 않는다."""
    await _seed(db, stage=0, credits=30)
    await _prices(db)

    first = await _start(client)
    assert first.status_code == 201
    assert await _balance(db) == 0
    await client.post(f"/api/v1/calls/{first.json()['call_id']}/abandon", headers=_auth())

    second = await _start(client)
    assert second.status_code == 201
    assert second.json()["call_id"] != first.json()["call_id"]
    assert await _balance(db) == 0  # 30 을 돌려받고 새 판에 30 을 냈다.

    refund = await db.scalar(
        select(CreditHistory).where(CreditHistory.idempotency_key == f"call:{first.json()['call_id']}:start:refund")
    )
    assert refund is not None and refund.change_amount == 30
    assert refund.transaction_type == "환불"

    # 같은 판을 또 돌려주지 않는다(이어하기 재진입).
    again = await _start(client)
    assert again.json()["call_id"] == second.json()["call_id"]
    assert await _balance(db) == 0


async def test_played_or_still_open_calls_are_not_refunded(client, db):
    await _seed(db, stage=0, credits=60)
    await _prices(db)

    first = await _start(client)
    await _played(db, first.json()["call_id"])
    await client.post(f"/api/v1/calls/{first.json()['call_id']}/abandon", headers=_auth())
    second = await _start(client)  # 열려 있는 판 — 이어하기 대상이라 돌려주지 않는다.
    assert second.status_code == 201
    assert await call_billing.refund_unplayed_calls(db, member_id=1) == 0
    assert await _balance(db) == 0


async def test_guest_stage_start_is_not_charged(client, db):
    await _seed(db, stage=0, status="guest")
    await _prices(db)

    started = await _start(client)
    assert started.status_code == 201
    assert await _balance(db) == 0


async def test_overseas_free_stage_start_is_not_charged(client, db):
    await _seed(db, stage=0)
    await _prices(db)
    await set_app_setting(db, "pricing.overseas_free", "true")
    await db.commit()

    started = await _start(client, US)
    assert started.status_code == 201
    assert await _balance(db) == 0


async def test_stage_price_zero_disables_the_charge(client, db):
    await _seed(db, stage=0)
    await _prices(db, start="0")

    started = await _start(client)
    assert started.status_code == 201
    assert await _balance(db) == 0


# ── 여자친구 통화 ─────────────────────────────────────────────────


async def test_girlfriend_start_pays_the_first_minute(client, db):
    await _seed(db, stage=3, credits=100)
    await _prices(db)

    before = datetime.now(timezone.utc)
    started = await _start(client)
    assert started.status_code == 201, started.text
    billing = started.json()["billing"]
    assert billing["per_minute"] == 30
    assert billing["billed_minutes"] == 1
    until = datetime.fromisoformat(billing["billed_until"])
    assert before + timedelta(seconds=59) <= until <= datetime.now(timezone.utc) + timedelta(seconds=60)
    # 도전 값은 받지 않는다 — 분 값만.
    assert await _balance(db) == 70
    call_id = started.json()["call_id"]
    keys = list(await db.scalars(select(CreditHistory.idempotency_key).where(CreditHistory.change_amount < 0)))
    assert keys == [f"call:{call_id}:min:1"]


async def test_girlfriend_start_without_enough_credit_is_402_and_creates_no_call(client, db):
    await _seed(db, stage=3, credits=20)
    await _prices(db)

    rejected = await _start(client)
    assert rejected.status_code == 402
    assert rejected.json()["detail"]["required"] == 30
    assert rejected.json()["detail"]["available"] == 20
    assert await _calls(db) == 0


async def test_tick_within_the_paid_minute_does_not_charge(client, db):
    await _seed(db, stage=3, credits=100)
    await _prices(db)
    started = (await _start(client)).json()

    tick = await _tick(client, started["call_id"])
    assert tick.status_code == 200
    assert tick.json() == {
        "billed_until": started["billing"]["billed_until"],
        "billed_minutes": 1,
        "per_minute": 30,
        "credit_balance": 70,
    }
    assert await _balance(db) == 70


async def test_tick_after_the_paid_minute_buys_the_next_one(client, db):
    await _seed(db, stage=3, credits=100)
    await _prices(db)
    call_id = (await _start(client)).json()["call_id"]
    await _expire(db, call_id)

    tick = await _tick(client, call_id)
    assert tick.status_code == 200
    body = tick.json()
    assert body["billed_minutes"] == 2
    assert body["per_minute"] == 30
    assert body["credit_balance"] == 40
    assert datetime.fromisoformat(body["billed_until"]) > datetime.now(timezone.utc)
    keys = sorted(await db.scalars(select(CreditHistory.idempotency_key).where(CreditHistory.change_amount < 0)))
    assert keys == [f"call:{call_id}:min:1", f"call:{call_id}:min:2"]


async def test_resuming_a_girlfriend_call_checks_the_minute(client, db):
    await _seed(db, stage=3, credits=100)
    await _prices(db)
    first = (await _start(client)).json()

    # 산 1분 안의 재진입은 그대로다.
    within = (await _start(client)).json()
    assert within["call_id"] == first["call_id"]
    assert within["billing"]["billed_minutes"] == 1
    assert await _balance(db) == 70

    # 지난 뒤의 재진입은 다음 1분을 산다(앞으로만 산다 — 떠나 있던 시간은 받지 않는다).
    await _expire(db, first["call_id"])
    later = (await _start(client)).json()
    assert later["billing"]["billed_minutes"] == 2
    assert await _balance(db) == 40


async def test_tick_without_enough_credit_is_402(client, db):
    await _seed(db, stage=3, credits=40)
    await _prices(db)
    call_id = (await _start(client)).json()["call_id"]
    await _expire(db, call_id)

    tick = await _tick(client, call_id)
    assert tick.status_code == 402
    assert tick.json()["detail"] == {
        "code": "INSUFFICIENT_CREDIT",
        "message": "크레딧이 부족합니다.",
        "required": 30,
        "available": 10,
    }
    call = await db.get(VideoChatting, call_id)
    await db.refresh(call)
    assert call.billed_minutes == 1
    assert await _balance(db) == 10


async def test_tick_on_a_stage_call_or_free_price_reports_zero(client, db):
    await _seed(db, stage=0, credits=30)
    await _prices(db)
    call_id = (await _start(client)).json()["call_id"]

    tick = await _tick(client, call_id)
    assert tick.status_code == 200
    assert tick.json() == {
        "billed_until": None,
        "billed_minutes": 0,
        "per_minute": 0,
        "credit_balance": 0,
    }


async def test_girlfriend_price_zero_disables_minute_billing(client, db):
    await _seed(db, stage=3)
    await _prices(db, per_minute="0")

    started = await _start(client)
    assert started.status_code == 201
    assert started.json()["billing"] == {"per_minute": 0, "billed_until": None, "billed_minutes": 0}
    tick = await _tick(client, started.json()["call_id"])
    assert tick.json()["per_minute"] == 0 and tick.json()["billed_until"] is None
    assert await _balance(db) == 0


async def test_tick_rejects_other_members_and_ended_calls(client, db):
    await _seed(db, stage=3, credits=100)
    await _prices(db)
    call_id = (await _start(client)).json()["call_id"]

    db.add(Member(id=2, status="active"))
    await db.commit()
    other = await client.post(f"/api/v1/calls/{call_id}/tick", headers=_auth(2))
    assert other.status_code == 404
    assert other.json()["detail"] == {"code": "CALL_NOT_FOUND"}

    call = await db.get(VideoChatting, call_id)
    call.status = "ended"
    await db.commit()
    ended = await _tick(client, call_id)
    assert ended.status_code == 409
    assert ended.json()["detail"] == {"code": "CALL_NOT_ACTIVE"}


async def test_the_same_minute_is_never_charged_twice(db):
    """tick 과 턴이 같은 분을 두고 겹쳐도 한 번만 받는다(행 잠금 + 원장 키)."""
    await _seed(db, stage=3, credits=100)
    await _prices(db)
    call = VideoChatting(member_id=1, character_id=1, member_character_id=1, status="active")
    db.add(call)
    await db.commit()
    moment = datetime.now(timezone.utc)

    first = await call_billing.ensure_minute_paid(db, call_id=call.id, member_id=1, now=moment)
    second = await call_billing.ensure_minute_paid(db, call_id=call.id, member_id=1, now=moment)
    assert first == second
    assert await _balance(db) == 70

    # 통화 행이 원장보다 뒤처진 경우(있어서는 안 되지만) — 같은 키의 분은 다시 받지 않는다.
    call.billed_minutes = 0
    call.billed_until = None
    await db.flush()
    again = await call_billing.ensure_minute_paid(db, call_id=call.id, member_id=1, now=moment)
    assert again.billed_minutes == 1
    assert await _balance(db) == 70


# ── 턴·오프닝·reaction 은 모자라면 402 ──────────────────────────────


@pytest.fixture
def stream_route(monkeypatch, db_session_factory):
    """스트림 라우트를 문(guard)까지만 돌린다. 문을 지나면 용량 획득에서 418 로 멈춘다."""
    monkeypatch.setattr(get_settings(), "chat_stream_enabled", True)
    monkeypatch.setattr(conversation_stream, "AsyncSessionLocal", db_session_factory)

    async def passed(request):
        raise HTTPException(status_code=418, detail={"code": "PASSED_GUARD"})

    monkeypatch.setattr(conversation_stream, "_acquire_request_lease", passed)
    app.dependency_overrides[get_stream_member_id] = lambda: 1


async def _girlfriend_call(db, *, credits: int, expired: bool) -> int:
    await _seed(db, stage=3, credits=credits, chat_enabled=True)
    await _prices(db)
    call = VideoChatting(
        member_id=1,
        character_id=1,
        member_character_id=1,
        status="active",
        billed_minutes=1,
        billed_until=datetime.now(timezone.utc) + (timedelta(seconds=-1) if expired else timedelta(seconds=60)),
    )
    db.add(call)
    await db.commit()
    return call.id


async def test_turn_and_opening_are_402_when_the_minute_cannot_be_bought(client, db, stream_route):
    await _girlfriend_call(db, credits=10, expired=True)

    turn = await client.post(
        "/api/v1/conversations/vivian_ai/messages:stream",
        json={"message": "안녕", "client_message_id": "msg-credit-1"},
    )
    assert turn.status_code == 402
    assert turn.json()["detail"]["code"] == "INSUFFICIENT_CREDIT"
    assert turn.json()["detail"]["required"] == 30

    opening = await client.post("/api/v1/conversations/vivian_ai/opening:stream", json={})
    assert opening.status_code == 402
    assert opening.json()["detail"]["code"] == "INSUFFICIENT_CREDIT"


async def test_turn_inside_the_paid_minute_passes_without_charge(client, db, stream_route):
    await _girlfriend_call(db, credits=10, expired=False)

    turn = await client.post(
        "/api/v1/conversations/vivian_ai/messages:stream",
        json={"message": "안녕", "client_message_id": "msg-credit-2"},
    )
    assert turn.status_code == 418
    assert await _balance(db) == 10


async def test_turn_after_the_paid_minute_buys_the_next_one(client, db, stream_route):
    call_id = await _girlfriend_call(db, credits=40, expired=True)

    turn = await client.post(
        "/api/v1/conversations/vivian_ai/messages:stream",
        json={"message": "안녕", "client_message_id": "msg-credit-3"},
    )
    assert turn.status_code == 418
    assert await _balance(db) == 10
    call = await db.get(VideoChatting, call_id)
    await db.refresh(call)
    assert call.billed_minutes == 2


async def test_reaction_is_402_when_the_minute_cannot_be_bought(client, db):
    call_id = await _girlfriend_call(db, credits=10, expired=True)

    reaction = await client.post(f"/api/v1/calls/{call_id}/reaction", headers=_auth(), json={})
    assert reaction.status_code == 402
    assert reaction.json()["detail"]["code"] == "INSUFFICIENT_CREDIT"


# ── 웹도 앱과 같은 규칙이다(2026-10-21 제품 결정) ─────────────────────

WEB = {"X-Client-Platform": "web"}


async def test_web_signup_gets_the_same_bonus(client, db, fake_google):
    await _prices(db)
    first = await client.post("/api/v1/auth/google", json={"id_token": "x" * 20}, headers=WEB)
    assert (await get_balance(db, first.json()["member"]["id"]))[0] == 200


async def test_web_stage_start_is_charged_and_402_like_the_app(client, db):
    await _seed(db, stage=0, credits=40)
    await _prices(db)
    # 웹은 해외 무료 스위치를 타지 않는다 — 해외 접속이어도 낸다.
    await set_app_setting(db, "pricing.overseas_free", "true")
    await db.commit()

    started = await _start(client, {**WEB, **US})
    assert started.status_code == 201
    assert await _balance(db) == 10

    await _played(db, started.json()["call_id"])
    started_call = await db.get(VideoChatting, started.json()["call_id"])
    started_call.status = "ended"
    await db.commit()
    rejected = await _start(client, WEB)
    assert rejected.status_code == 402
    assert rejected.json()["detail"]["required"] == 30
    assert await _calls(db) == 1


async def test_web_girlfriend_call_buys_minutes_like_the_app(client, db):
    await _seed(db, stage=3, credits=70)
    await _prices(db)

    started = await _start(client, WEB)
    assert started.json()["billing"]["per_minute"] == 30
    call_id = started.json()["call_id"]
    await _expire(db, call_id)
    tick = await client.post(f"/api/v1/calls/{call_id}/tick", headers={**_auth(), **WEB})
    assert tick.json()["billed_minutes"] == 2
    assert tick.json()["credit_balance"] == 10

    await _expire(db, call_id)
    short = await client.post(f"/api/v1/calls/{call_id}/tick", headers={**_auth(), **WEB})
    assert short.status_code == 402
    assert short.json()["detail"]["code"] == "INSUFFICIENT_CREDIT"


async def test_web_turn_is_402_when_the_minute_cannot_be_bought(client, db, stream_route):
    await _girlfriend_call(db, credits=10, expired=True)

    turn = await client.post(
        "/api/v1/conversations/vivian_ai/messages:stream",
        headers=WEB,
        json={"message": "안녕", "client_message_id": "msg-credit-web"},
    )
    assert turn.status_code == 402
    assert turn.json()["detail"]["code"] == "INSUFFICIENT_CREDIT"
