"""채팅방 메시지 크레딧(2026-10-21, `services.credit.chat_billing`).

보려는 것:

- 통화 밖 사용자 메시지 한 개에 `price.chat_message_cost` 를 받는다. 스트림은 턴을 원장에 넣는
  트랜잭션에서, 옛 `/messages` 는 위임 전에 받는다.
- 모자라면 402 `INSUFFICIENT_CREDIT` 이고 턴·이력이 남지 않는다.
- 같은 `client_message_id` 재시도는 다시 받지 않는다.
- 답을 만들기 전에 버린 메시지는 돌려준다.
- 통화 안의 턴·게스트·해외 무료·가격 0 은 받지 않는다. 웹은 통화 밖 글 채팅이 403 이 먼저다.
"""

from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import func, select, update

from app.api.routes import conversation_stream
from app.api.routes.conversation_stream import get_stream_member_id
from app.api.schemas.chat_stream import ChatStreamRequest
from app.config import get_settings
from app.main import app
from app.models.character.character import Character
from app.models.chatting.chat_stream_turn import ChatStreamTurn
from app.models.chatting.chatting_history import ChattingHistory
from app.models.chatting.video_chatting import VideoChatting
from app.models.credit.credit_history import CreditHistory
from app.models.member.member import Member
from app.models.member.member_character import MemberCharacter
from app.services.auth import create_access_token
from app.services.chat_stream.context import StreamContext
from app.services.credit import chat_billing, get_balance
from app.services.credit.ledger import grant_credits
from tests.app_settings_seed import set_app_setting

US = {"CloudFront-Viewer-Country": "US"}
WEB = {"X-Client-Platform": "web"}


def _auth(member_id: int = 1) -> dict[str, str]:
    return {"Authorization": f"Bearer {create_access_token(member_id)}"}


async def _seed(db, *, credits: int = 0, status: str = "active", price: str = "10") -> None:
    """여자친구 단계 회원 하나와 채팅이 열린 캐릭터 하나."""
    db.add(Member(id=1, status=status))
    db.add(Character(id=1, name="Vivian", handle="vivian_ai", call_enabled=True, chat_enabled=True))
    await db.flush()
    db.add(MemberCharacter(id=1, member_id=1, character_id=1, cleared_stage_count=3))
    await db.flush()
    if credits:
        await grant_credits(db, member_id=1, paid=credits, bonus=0)
    await set_app_setting(db, "price.chat_message_cost", price)
    await db.commit()


async def _balance(db) -> int:
    db.expire_all()
    return (await get_balance(db, 1))[0]


async def _turns(db) -> int:
    return await db.scalar(select(func.count()).select_from(ChatStreamTurn))


async def _keys(db) -> list[tuple[str, int]]:
    rows = await db.execute(
        select(CreditHistory.idempotency_key, CreditHistory.change_amount)
        .where(CreditHistory.reference_type == chat_billing.REFERENCE_TYPE)
        .order_by(CreditHistory.id)
    )
    return [(key, amount) for key, amount in rows.all()]


class _Lease:
    async def enter_binding_wait(self) -> None:
        return None

    async def aclose(self) -> None:
        return None


@pytest.fixture
def stream_route(monkeypatch, db_session_factory):
    """스트림 라우트를 run 확보까지 돌린다. run 확보는 실패(None)로 둔다 → 502, 턴은 지운다."""
    monkeypatch.setattr(get_settings(), "chat_stream_enabled", True)
    monkeypatch.setattr(conversation_stream, "AsyncSessionLocal", db_session_factory)

    async def lease(request):
        return _Lease()

    async def no_run(*args, **kwargs):
        return None

    monkeypatch.setattr(conversation_stream, "_acquire_request_lease", lease)
    monkeypatch.setattr(conversation_stream.chat_svc, "ensure_run_for_stream", no_run)
    app.dependency_overrides[get_stream_member_id] = lambda: 1


async def _send(client, *, cmid: str = "chat-msg-1", headers: dict | None = None):
    return await client.post(
        "/api/v1/conversations/vivian_ai/messages:stream",
        headers=headers or {},
        json={"message": "보고 싶었어", "client_message_id": cmid},
    )


def _context(call_id: int | None = None) -> StreamContext:
    return StreamContext(
        character_id=1,
        character_uid=None,  # 원장 입장은 쓰지 않는다
        character_handle="vivian_ai",
        chatting_room_id=1,
        video_chatting_id=call_id,
    )


async def _room(db) -> None:
    from app.services.chatting_room import get_or_create_room

    await get_or_create_room(db, member_id=1, character_id=1)
    await db.commit()


# ── 스트림(messages:stream) ───────────────────────────────────────


async def test_stream_message_is_charged_when_the_turn_is_admitted(db, monkeypatch, db_session_factory):
    await _seed(db, credits=25)
    await _room(db)
    monkeypatch.setattr(conversation_stream, "AsyncSessionLocal", db_session_factory)
    body = ChatStreamRequest(message="보고 싶었어", client_message_id="chat-msg-admit")

    binding = await conversation_stream._admit_turn_tx(member_id=1, context=_context(), body=body)
    assert binding.created is True
    assert binding.video_chatting_id is None
    assert await _balance(db) == 15
    assert await _keys(db) == [(f"chat-message:{binding.turn_id}", -10)]

    # 같은 client_message_id 재시도는 같은 턴이다 — 다시 받지 않는다.
    again = await conversation_stream._admit_turn_tx(member_id=1, context=_context(), body=body)
    assert again.turn_id == binding.turn_id
    assert again.created is False
    assert await _balance(db) == 15


async def test_stream_message_without_enough_credit_is_402_and_leaves_no_turn(client, db, stream_route):
    await _seed(db, credits=5)

    rejected = await _send(client)
    assert rejected.status_code == 402, rejected.text
    assert rejected.json() == {
        "detail": {
            "code": "INSUFFICIENT_CREDIT",
            "message": "크레딧이 부족합니다.",
            "required": 10,
            "available": 5,
        }
    }
    assert await _turns(db) == 0
    assert await _balance(db) == 5
    assert await _keys(db) == []


async def test_stream_message_dropped_before_generation_is_refunded(client, db, stream_route):
    await _seed(db, credits=30)

    failed = await _send(client)
    assert failed.status_code == 502
    assert failed.json()["detail"]["code"] == "CHAT_STREAM_UNAVAILABLE"
    # 턴은 지워졌고, 받은 값은 같은 트랜잭션에서 돌려줬다.
    assert await _turns(db) == 0
    assert await _balance(db) == 30
    keys = await _keys(db)
    assert [amount for _key, amount in keys] == [-10, 10]
    assert keys[1][0] == f"{keys[0][0]}:refund"


async def test_unbound_turn_expired_by_the_unfinished_limit_is_refunded(db, monkeypatch, db_session_factory):
    """접수 commit 뒤 run 연결 전에 프로세스가 죽어 남은 턴. 미완료 상한이 지울 때 받은 값을 돌려준다."""
    await _seed(db, credits=30)
    await _room(db)
    monkeypatch.setattr(conversation_stream, "AsyncSessionLocal", db_session_factory)
    monkeypatch.setattr(get_settings(), "chat_stream_max_unfinished_per_pair", 1)

    orphan = await conversation_stream._admit_turn_tx(
        member_id=1, context=_context(),
        body=ChatStreamRequest(message="보고 싶었어", client_message_id="chat-msg-orphan"),
    )
    await db.execute(
        update(ChatStreamTurn)
        .where(ChatStreamTurn.id == orphan.turn_id)
        .values(created_at=datetime.now(timezone.utc) - timedelta(hours=1))
    )
    await db.commit()
    assert await _balance(db) == 20

    fresh = await conversation_stream._admit_turn_tx(
        member_id=1, context=_context(),
        body=ChatStreamRequest(message="왜 답이 없어", client_message_id="chat-msg-fresh"),
    )
    assert fresh.created is True
    assert await db.get(ChatStreamTurn, orphan.turn_id, populate_existing=True) is None
    # 지운 턴의 값은 돌려주고, 새 턴의 값만 남는다.
    assert await _balance(db) == 20
    assert await _keys(db) == [
        (f"chat-message:{orphan.turn_id}", -10),
        (f"chat-message:{orphan.turn_id}:refund", 10),
        (f"chat-message:{fresh.turn_id}", -10),
    ]


async def test_call_turn_is_not_charged_per_message(db, monkeypatch, db_session_factory):
    """통화 안의 턴은 분 과금이 받는다. 메시지 값은 받지 않는다."""
    await _seed(db, credits=25)
    await _room(db)
    db.add(
        VideoChatting(
            member_id=1,
            character_id=1,
            member_character_id=1,
            status="active",
            started_at=datetime.now(timezone.utc),
        )
    )
    await db.commit()
    monkeypatch.setattr(conversation_stream, "AsyncSessionLocal", db_session_factory)
    body = ChatStreamRequest(message="통화 중", client_message_id="call-msg-1")

    binding = await conversation_stream._admit_turn_tx(member_id=1, context=_context(), body=body)
    assert binding.video_chatting_id is not None
    assert await _balance(db) == 25
    assert await _keys(db) == []


@pytest.mark.parametrize(
    ("status", "price", "headers", "overseas_free"),
    [
        ("guest", "10", {}, "false"),
        ("active", "0", {}, "false"),
        ("active", "10", US, "true"),
    ],
    ids=["guest", "price-zero", "overseas-free"],
)
async def test_free_viewers_are_not_charged(client, db, stream_route, status, price, headers, overseas_free):
    await _seed(db, credits=0, status=status, price=price)
    await set_app_setting(db, "pricing.overseas_free", overseas_free)
    await db.commit()

    # 값을 받지 않으니 잔액 0 이어도 402 가 아니라 run 확보(502)까지 간다.
    response = await _send(client, headers=headers)
    assert response.status_code == 502, response.text
    assert await _keys(db) == []


async def test_web_text_chat_is_still_403_before_any_charge(client, db, stream_route):
    await _seed(db, credits=30)

    response = await _send(client, headers=WEB)
    assert response.status_code == 403
    assert response.json()["detail"]["code"] == "TEXT_CHAT_DISABLED"
    assert await _balance(db) == 30


# ── 옛 POST /messages ─────────────────────────────────────────────


async def _legacy(client):
    return await client.post(
        "/api/v1/conversations/vivian_ai/messages", headers=_auth(), json={"message": "안녕"}
    )


async def test_legacy_message_is_charged(client, db, delegate_chat):
    await _seed(db, credits=25)
    delegate_chat(["나도 보고 싶었어."])

    sent = await _legacy(client)
    assert sent.status_code == 201, sent.text
    assert await _balance(db) == 15
    keys = await _keys(db)
    assert len(keys) == 1 and keys[0][0].startswith("chat-message:req:") and keys[0][1] == -10


async def test_legacy_message_without_enough_credit_is_402_and_stores_nothing(client, db, delegate_chat):
    await _seed(db, credits=5)
    delegate_chat(["보내지면 안 되는 답"])

    rejected = await _legacy(client)
    assert rejected.status_code == 402
    assert rejected.json()["detail"]["code"] == "INSUFFICIENT_CREDIT"
    assert rejected.json()["detail"]["required"] == 10
    count = await db.scalar(
        select(func.count()).select_from(ChattingHistory).where(ChattingHistory.sender_type == "user")
    )
    assert count == 0
    assert await _balance(db) == 5


async def test_legacy_message_is_refunded_when_delegation_fails(client, db, monkeypatch):
    await _seed(db, credits=25)
    from tests.finalization_helpers import stub_run_identity

    stub_run_identity(monkeypatch)

    async def ensure_run(*args, **kwargs):
        return "run-test"

    async def send_turn(*args, **kwargs):
        return None

    monkeypatch.setattr("app.services.character_chat.service.chat_svc.ensure_run", ensure_run)
    monkeypatch.setattr("app.services.character_chat.service.chat_svc.send_turn", send_turn)

    failed = await _legacy(client)
    assert failed.status_code == 502
    assert await _balance(db) == 25
    assert [amount for _key, amount in await _keys(db)] == [-10, 10]


async def test_refund_is_applied_only_once(db):
    await _seed(db, credits=25)
    await chat_billing.charge_message(db, member_id=1, key="chat-message:once")
    await db.commit()
    assert await chat_billing.refund_message(db, key="chat-message:once") == 10
    assert await chat_billing.refund_message(db, key="chat-message:once") == 0
    assert await chat_billing.refund_message(db, key="chat-message:never-charged") == 0
    await db.commit()
    assert await _balance(db) == 25
