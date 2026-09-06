"""채팅 턴에 사진이 붙는 경로 — 이력 기록과 프롬프트 격리.

planner 를 끄면 DEFAULT_PLAN(situation_tags=("general",), emotion="neutral")이 되고
"general"은 사진 허용 태그라, 후보만 있으면 사진이 붙는다.
"""

from datetime import UTC, datetime

from sqlalchemy import select

from app.models import (
    Character,
    ChattingHistory,
    ChattingMedia,
    FileStore,
    Media,
    Member,
    Voice,
)
from app.models.character.character_photo import CharacterPhoto, PhotoStatus
from app.services.character_chat import service as character_chat_service
from app.services.character_chat.llm.types import ChatCompletion
from app.services.character_chat.planner import TurnPlanner
from app.services.character_chat.service import _recent_turns, send_message


class FakeChatClient:
    async def complete(self, request):
        return ChatCompletion(content="나 방금 씻고 나왔어.", model="fake-model")


def _planner_off() -> TurnPlanner:
    return TurnPlanner(client=None, enabled=False)


def _freeze_service_times(monkeypatch, *times: datetime) -> None:
    remaining = iter(times)

    class FrozenDateTime(datetime):
        @classmethod
        def now(cls, tz=None):
            return next(remaining)

    monkeypatch.setattr(character_chat_service, "datetime", FrozenDateTime, raising=False)


async def _seed(db, *, with_photo: bool) -> tuple[int, int]:
    voice = Voice(description="v")
    db.add(voice)
    await db.flush()
    character = Character(
        voice_id=voice.id, name="한소민", handle="somin", chat_enabled=True
    )
    member = Member(nickname="t", status="active", email="t@example.com")
    db.add_all([character, member])
    await db.flush()

    if with_photo:
        media = Media(media_type="image", status="ready")
        db.add(media)
        await db.flush()
        db.add(
            FileStore(
                media_id=media.id,
                variant_type="original",
                key="api-svc/characters/1/chat/selfie/original.png",
                size_byte=100,
            )
        )
        db.add(
            CharacterPhoto(
                character_id=character.id,
                media_id=media.id,
                photo_key="selfie",
                scenario="night_wind_down",
                mood="good",
                title="셀카",
                sort_order=0,
                status=PhotoStatus.LIVE,
            )
        )
        await db.flush()
    return member.id, character.id


async def test_photo_is_attached_and_logged(db, delegate_chat):
    member_id, character_id = await _seed(db, with_photo=True)
    delegate_chat(["나 방금 씻고 나왔어."])
    result = await send_message(
        db,
        member_id=member_id,
        character_ref="somin",
        message="뭐해?",
        chat_client=FakeChatClient(),
        planner=_planner_off(),
    )

    assert result.photo is not None
    assert result.photo["photo_key"] == "selfie"

    # 사진도 이력에 한 행으로 남는다.
    photo_rows = list(
        await db.scalars(
            select(ChattingHistory).where(
                ChattingHistory.chatting_room_id == result.room_id,
                ChattingHistory.message_type == "photo",
            )
        )
    )
    assert len(photo_rows) == 1
    assert photo_rows[0].id == result.photo["message_id"]

    # chatting_media 로 media 와 연결된다.
    link = await db.scalar(
        select(ChattingMedia).where(
            ChattingMedia.chatting_history_id == photo_rows[0].id
        )
    )
    assert link is not None and link.media_id == result.photo["media_id"]


async def test_photo_uses_its_event_creation_time(db, monkeypatch, delegate_chat):
    request_received_at = datetime(2026, 9, 4, 9, 0, tzinfo=UTC)
    response_committed_at = datetime(2026, 9, 4, 9, 0, 5, tzinfo=UTC)
    photo_created_at = datetime(2026, 9, 4, 9, 0, 6, tzinfo=UTC)
    _freeze_service_times(
        monkeypatch,
        request_received_at,
        response_committed_at,
        photo_created_at,
    )
    member_id, _ = await _seed(db, with_photo=True)

    delegate_chat(["나 방금 씻고 나왔어."])
    result = await send_message(
        db,
        member_id=member_id,
        character_ref="somin",
        message="뭐해?",
        chat_client=FakeChatClient(),
        planner=_planner_off(),
    )

    photo_history = await db.scalar(
        select(ChattingHistory).where(
            ChattingHistory.chatting_room_id == result.room_id,
            ChattingHistory.message_type == "photo",
        )
    )
    assert photo_history.occurred_at.replace(tzinfo=UTC) == photo_created_at


async def test_photo_row_does_not_enter_prompt_context(db, delegate_chat):
    """사진 행이 다음 턴 프롬프트에 섞이면 LLM 이 빈 발화를 읽게 된다."""
    member_id, character_id = await _seed(db, with_photo=True)
    delegate_chat(["나 방금 씻고 나왔어."])
    result = await send_message(
        db,
        member_id=member_id,
        character_ref="somin",
        message="뭐해?",
        chat_client=FakeChatClient(),
        planner=_planner_off(),
    )
    assert result.photo is not None

    turns = await _recent_turns(db, result.room_id, 80)
    assert [t.content for t in turns] == ["뭐해?", "나 방금 씻고 나왔어."]


async def test_no_photo_when_character_has_none(db, delegate_chat):
    member_id, _ = await _seed(db, with_photo=False)
    delegate_chat(["나 방금 씻고 나왔어."])
    result = await send_message(
        db,
        member_id=member_id,
        character_ref="somin",
        message="뭐해?",
        chat_client=FakeChatClient(),
        planner=_planner_off(),
    )
    assert result.photo is None
    assert (
        await db.scalar(
            select(ChattingHistory).where(
                ChattingHistory.chatting_room_id == result.room_id,
                ChattingHistory.message_type == "photo",
            )
        )
        is None
    )


async def test_last_chatting_id_points_to_photo_row(db, delegate_chat):
    """사진이 마지막에 붙으면 방의 마지막 메시지도 그것이어야 한다."""
    from app.models import ChattingRoom

    member_id, _ = await _seed(db, with_photo=True)
    delegate_chat(["나 방금 씻고 나왔어."])
    result = await send_message(
        db,
        member_id=member_id,
        character_ref="somin",
        message="뭐해?",
        chat_client=FakeChatClient(),
        planner=_planner_off(),
    )
    assert result.photo is not None
    room = await db.get(ChattingRoom, result.room_id)
    assert room.last_chatting_id == result.photo["message_id"]
