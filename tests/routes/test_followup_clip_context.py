"""클립 선택이 참고하는 대화 맥락의 경계.

앱이 유저 발화를 실어 보내면 그 두 줄만 본다. 못 실어 보내는 옛 버전이면 DB 를
읽는데, 그때 **이번 판의 이력만** 봐야 한다. `chatting_history` 는 방 단위로 쌓여
지난 통화까지 들어 있고, 판이 바뀌면 관계도 상황도 새로 시작하기 때문이다.
"""

from datetime import datetime, timedelta, timezone

import pytest

from app.api.routes import characters as characters_route
from app.models.character.character import Character
from app.models.chatting.chat_stream_turn import ChatStreamTurn
from app.models.chatting.chatting_history import ChattingHistory
from app.models.chatting.chatting_room import ChattingRoom
from app.models.member.member import Member
from app.models.member.member_character import MemberCharacter
from tests.app_settings_seed import seed_app_settings
from tests.chat_clients import stub_clients


async def _seed(db):
    member = Member(id=1, nickname="tester")
    character = Character(id=1, is_active=True, name="이서연", handle="lee-seoyeon")
    db.add_all([member, character])
    await db.flush()
    link = MemberCharacter(id=1, member_id=1, character_id=1)
    db.add(link)
    await db.flush()
    room = ChattingRoom(id=1, member_id=1, character_id=1, member_character_id=link.id)
    db.add(room)
    await db.flush()
    return member, character, room


@pytest.mark.asyncio
async def test_run_boundary_excludes_the_previous_call(db):
    """지난 판의 말은 경계 밖이다."""
    await _seed(db)
    now = datetime.now(timezone.utc)

    # 지난 판 — 한참 전.
    db.add(ChatStreamTurn(
        id="turn-old", member_id=1, character_id=1, chatting_room_id=1,
        client_message_id="c-old", user_message="지난 판", chat_svc_run_id="run-old",
        status="completed", created_at=now - timedelta(hours=2),
    ))
    db.add(ChattingHistory(
        chatting_room_id=1, sender_type="character", message_type="text",
        content="지난 판의 웃긴 이야기", created_at=now - timedelta(hours=2),
    ))
    # 이번 판.
    db.add(ChatStreamTurn(
        id="turn-new", member_id=1, character_id=1, chatting_room_id=1,
        client_message_id="c-new", user_message="이번 판", chat_svc_run_id="run-new",
        status="completed", created_at=now - timedelta(minutes=1),
    ))
    db.add(ChattingHistory(
        chatting_room_id=1, sender_type="character", message_type="text",
        content="이번 판의 첫 마디", created_at=now - timedelta(minutes=1),
    ))
    await db.flush()

    since = await characters_route._current_run_started_at(db, 1, 1)

    assert since is not None
    # 이번 판의 첫 턴 시각이다 — 지난 판의 말(2시간 전)은 이보다 앞선다.
    #
    # SQLite 는 시간대를 떼고 돌려주므로 여기서 다시 붙여 비교한다. 운영(Postgres)
    # 에서는 그대로 aware 로 온다.
    aware = since if since.tzinfo else since.replace(tzinfo=timezone.utc)
    assert aware > now - timedelta(hours=1)


@pytest.mark.asyncio
async def test_no_run_means_no_boundary(db):
    """판을 모르면 경계를 두지 않는다.

    스트림을 안 쓰는 옛 경로에는 판이 없다. 없는 경계를 지어내는 것보다 예전처럼
    방 전체를 보는 편이 낫다.
    """
    await _seed(db)

    assert await characters_route._current_run_started_at(db, 1, 1) is None


def test_clip_context_expands_hostile_initialism_without_changing_normal_text():
    assert characters_route._clip_context_user_message("ㄷㅊ") == "ㄷㅊ (닥쳐)"
    assert characters_route._clip_context_user_message("  안녕하세요  ") == "안녕하세요"


@pytest.mark.asyncio
async def test_old_client_followup_context_reads_chat_reference_body(db, monkeypatch):
    from app.api.schemas.conversation import FollowupPickRequest
    from app.services.character import chat_svc

    await _seed(db)
    now = datetime.now(timezone.utc)
    db.add(ChatStreamTurn(
        id="turn-ref", member_id=1, character_id=1, chatting_room_id=1,
        client_message_id="client-ref", user_message="이번 판",
        chat_svc_run_id="run-ref", generation_job_id="job-ref", generation_attempt=1,
        execution_mode="inline", terminal_event_id=55, status="completed", created_at=now,
    ))
    await db.flush()
    ref = ChattingHistory(
        chatting_room_id=1, sender_type="character", message_type="text", content=None,
        chat_stream_turn_id="turn-ref", chat_segment_index=0, created_at=now, occurred_at=now,
    )
    db.add(ref)
    await db.commit()
    contexts = []

    async def source(*_args):
        return 200, {
            "runId": "run-ref", "clientMessageId": "client-ref",
            "generationJobId": "job-ref", "turnNo": 1, "attempt": 1,
            "executionMode": "inline", "status": "ready", "userMessage": "이번 판",
            "terminal": {"eventId": 55, "eventType": "output_ready",
                         "occurredAt": now.isoformat(),
                         "data": {"turnNo": 1, "attempt": 1,
                                  "segments": [{"segmentId": "s0", "text": "Chat에만 있는 말"}]}},
        }

    async def clips(*_args, **_kwargs):
        return {"reaction": [], "followup": [], "action": []}

    async def pick(_pool, **kwargs):
        contexts.append(kwargs["context"])
        return None

    monkeypatch.setattr(chat_svc, "generation_result", source)
    monkeypatch.setattr(characters_route.clip_service, "call_clips", clips)
    monkeypatch.setattr(characters_route, "pick_clip", pick)
    await characters_route.pick_followup_clip(
        1, FollowupPickRequest(reply_text="방금 답변", stage=1), db=db, member_id=1,
        clients=stub_clients(clip_pick_llm=None),
    )
    assert "캐릭터: Chat에만 있는 말" in contexts[0]
    await db.refresh(ref)
    assert ref.content is None


@pytest.mark.parametrize("user_message", ["앱 발화", ""])
async def test_clip_provider_runs_after_actual_db_checkout_returned(tmp_path, monkeypatch, user_message):
    from sqlalchemy import event
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
    from app.db.base import Base
    from app.api.schemas.conversation import FollowupPickRequest

    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'clip.db'}", pool_size=1, max_overflow=0)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    checked_out = 0
    def checkout(*args):
        nonlocal checked_out
        checked_out += 1
    def checkin(*args):
        nonlocal checked_out
        checked_out -= 1
    event.listen(engine.sync_engine, "checkout", checkout)
    event.listen(engine.sync_engine, "checkin", checkin)
    async with factory() as db:
        await _seed(db)
        # 단계 상한이 `stage.min_clips` 를 읽는다. 따로 만든 엔진이라 공용 픽스처의 설정 행이 없다.
        await seed_app_settings(db)
        db.add(ChattingHistory(chatting_room_id=1, sender_type="user", message_type="text", content="DB 발화"))
        await db.commit()
    async def clips(db, *_args, **_kwargs):
        # A real checkout, even when the candidate catalog normally hits cache.
        from sqlalchemy import select
        await db.scalar(select(Character.id))
        return {"reaction": [], "followup": [], "action": []}
    async def pick(*_args, **_kwargs):
        assert checked_out == 0, "DB connection held across provider call"
        async with factory() as other:
            from sqlalchemy import select
            assert await other.scalar(select(Character.id)) == 1
        return None
    monkeypatch.setattr(characters_route.clip_service, "call_clips", clips)
    monkeypatch.setattr(characters_route, "pick_clip", pick)
    try:
        async with factory() as db:
            await characters_route.pick_followup_clip(1, FollowupPickRequest(
                reply_text="답", stage=1, user_message=user_message), db=db, member_id=1,
                clients=stub_clients(clip_pick_llm=None))
    finally:
        await engine.dispose()
