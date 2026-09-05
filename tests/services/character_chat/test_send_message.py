from datetime import UTC, datetime, timezone

import pytest
from fastapi import HTTPException
from sqlalchemy import func, select

from app.models import Character, ChattingHistory, ChattingRoom, Member, Voice
from app.models.character.character_chapter import CharacterChapter
from app.services.character_chat import service as character_chat_service
from app.services.character_chat.llm.types import ChatCompletion, LLMError
from app.services.character_chat.planner import TurnPlanner
from app.services.character_chat.service import send_message


class FakeChatClient:
    def __init__(self, *, fail: bool = False):
        self.fail = fail

    async def complete(self, request):
        if self.fail:
            raise LLMError("provider down")
        return ChatCompletion(
            content="나라끼리 붙는 거라고? 스케일 크네.\n\n근데 네가 뛰는 것도 아닌데 왜 그래?",
            model="fake-model",
        )


class UnexpectedChatClient:
    async def complete(self, request):
        raise AssertionError("delegated character must not use the local LLM")


def _planner_off() -> TurnPlanner:
    return TurnPlanner(client=None, enabled=False)


def _freeze_service_times(monkeypatch, *times: datetime) -> None:
    remaining = iter(times)

    class FrozenDateTime(datetime):
        @classmethod
        def now(cls, tz=None):
            return next(remaining)

    monkeypatch.setattr(character_chat_service, "datetime", FrozenDateTime, raising=False)


def _utc(value: datetime) -> datetime:
    return value.replace(tzinfo=UTC)


async def _seed(db) -> tuple[int, int]:
    voice = Voice(description="test voice")
    db.add(voice)
    await db.flush()
    character = Character(
        voice_id=voice.id, name="비비안 로웬", handle="vivian", chat_enabled=True
    )
    member = Member(nickname="tester", status="active", email="t@example.com")
    db.add_all([character, member])
    await db.flush()
    return member.id, character.id


async def _mark_chat_ready(db, character: Character) -> None:
    db.add_all(
        [
            CharacterChapter(
                character_id=character.id,
                number=number,
                mode="CHAPTER" if number <= 3 else "FREE_CHAT",
                entry_stage={1: "STRANGER", 2: "ACQUAINTANCE", 3: "FLIRTING"}.get(number, "DATING"),
                title=f"{number}장",
                goal=f"{number}장 목표",
                turn_limit=15 if number <= 3 else None,
                chat_chapter_revision=f"chapter-{number}-v1",
                synced_at=datetime.now(timezone.utc),
            )
            for number in (1, 2, 3, 4)
        ]
    )
    await db.flush()


async def test_send_message_creates_room_and_persists_turns(db, delegate_chat):
    member_id, character_id = await _seed(db)
    delegate_chat(
        [
            "나라끼리 붙는 거라고? 스케일 크네.",
            "근데 네가 뛰는 것도 아닌데 왜 그래?",
        ]
    )
    result = await send_message(
        db,
        member_id=member_id,
        character_ref="vivian",
        message="안녕!",
        chat_client=FakeChatClient(),
        planner=_planner_off(),
    )
    assert [seg.content for seg in result.replies] == [
        "나라끼리 붙는 거라고? 스케일 크네.",
        "근데 네가 뛰는 것도 아닌데 왜 그래?",
    ]
    assert result.model == "chat-svc"
    room = await db.scalar(select(ChattingRoom).where(ChattingRoom.member_id == member_id))
    assert room is not None and room.character_id == character_id
    assert room.last_chatting_id == result.replies[-1].message_id
    rows = list(
        await db.scalars(
            select(ChattingHistory)
            .where(ChattingHistory.chatting_room_id == room.id)
            .order_by(ChattingHistory.id)
        )
    )
    assert [(r.sender_type, r.content) for r in rows] == [
        ("user", "안녕!"),
        ("character", "나라끼리 붙는 거라고? 스케일 크네."),
        ("character", "근데 네가 뛰는 것도 아닌데 왜 그래?"),
    ]
    assert [r.id for r in rows[1:]] == [seg.message_id for seg in result.replies]


async def test_send_message_stamps_request_and_response_occurrence_times(
    db, monkeypatch, delegate_chat
):
    request_received_at = datetime(2026, 9, 4, 9, 0, tzinfo=UTC)
    response_committed_at = datetime(2026, 9, 4, 9, 0, 5, tzinfo=UTC)
    _freeze_service_times(monkeypatch, request_received_at, response_committed_at)
    member_id, _ = await _seed(db)
    delegate_chat(
        [
            "나라끼리 붙는 거라고? 스케일 크네.",
            "근데 네가 뛰는 것도 아닌데 왜 그래?",
        ]
    )

    result = await send_message(
        db,
        member_id=member_id,
        character_ref="vivian",
        message="안녕!",
        chat_client=FakeChatClient(),
        planner=_planner_off(),
    )

    rows = list(
        await db.scalars(
            select(ChattingHistory)
            .where(ChattingHistory.chatting_room_id == result.room_id)
            .order_by(ChattingHistory.id)
        )
    )
    assert _utc(rows[0].occurred_at) == request_received_at
    assert {_utc(row.occurred_at) for row in rows[1:]} == {response_committed_at}


async def test_late_direct_response_does_not_rewind_last_chatting_id(
    db, monkeypatch, delegate_chat
):
    later_request = datetime(2026, 9, 4, 10, 0, tzinfo=UTC)
    later_response = datetime(2026, 9, 4, 10, 0, 5, tzinfo=UTC)
    older_request = datetime(2026, 9, 4, 9, 0, tzinfo=UTC)
    older_response = datetime(2026, 9, 4, 9, 0, 5, tzinfo=UTC)
    _freeze_service_times(
        monkeypatch,
        later_request,
        later_response,
        older_request,
        older_response,
    )
    member_id, _ = await _seed(db)
    delegate_chat(
        [
            "나라끼리 붙는 거라고? 스케일 크네.",
            "근데 네가 뛰는 것도 아닌데 왜 그래?",
        ]
    )

    later = await send_message(
        db,
        member_id=member_id,
        character_ref="vivian",
        message="나중 요청",
        chat_client=FakeChatClient(),
        planner=_planner_off(),
    )
    await send_message(
        db,
        member_id=member_id,
        character_ref="vivian",
        message="먼저 도착했어야 할 요청",
        chat_client=FakeChatClient(),
        planner=_planner_off(),
    )

    room = await db.get(ChattingRoom, later.room_id)
    assert room.last_chatting_id == later.replies[-1].message_id


async def test_second_message_reuses_room(db, delegate_chat):
    member_id, _ = await _seed(db)
    delegate_chat(
        [
            "나라끼리 붙는 거라고? 스케일 크네.",
            "근데 네가 뛰는 것도 아닌데 왜 그래?",
        ]
    )
    for msg in ["안녕!", "오늘 뭐 해?"]:
        await send_message(
            db,
            member_id=member_id,
            character_ref="vivian",
            message=msg,
            chat_client=FakeChatClient(),
            planner=_planner_off(),
        )
    room_count = await db.scalar(select(func.count()).select_from(ChattingRoom))
    assert room_count == 1
    history_count = await db.scalar(select(func.count()).select_from(ChattingHistory))
    assert history_count == 6


async def test_numeric_character_ref_resolves_by_id(db, delegate_chat):
    member_id, character_id = await _seed(db)
    delegate_chat(
        [
            "나라끼리 붙는 거라고? 스케일 크네.",
            "근데 네가 뛰는 것도 아닌데 왜 그래?",
        ]
    )
    result = await send_message(
        db,
        member_id=member_id,
        character_ref=str(character_id),
        message="안녕!",
        chat_client=FakeChatClient(),
        planner=_planner_off(),
    )
    assert result.room_id > 0


async def test_unknown_character_raises_404(db):
    member_id, _ = await _seed(db)
    with pytest.raises(HTTPException) as exc_info:
        await send_message(
            db,
            member_id=member_id,
            character_ref="nobody",
            message="안녕!",
            chat_client=FakeChatClient(),
            planner=_planner_off(),
        )
    assert exc_info.value.status_code == 404


async def test_llm_failure_persists_nothing(db):
    member_id, _ = await _seed(db)
    with pytest.raises(HTTPException) as exc_info:
        await send_message(
            db,
            member_id=member_id,
            character_ref="vivian",
            message="안녕!",
            chat_client=FakeChatClient(fail=True),
            planner=_planner_off(),
        )
    assert exc_info.value.status_code == 502
    history_count = await db.scalar(select(func.count()).select_from(ChattingHistory))
    assert history_count == 0


@pytest.mark.parametrize("run_available", [False, True])
async def test_delegation_failure_never_falls_back_to_local_llm(
    db, monkeypatch, run_available
):
    member_id, character_id = await _seed(db)
    character = await db.get(Character, character_id)
    await _mark_chat_ready(db, character)

    async def no_remote_stage(*args, **kwargs):
        return None

    async def ensure_run(member_id_arg, ledger_character_id, character_uid):
        assert (member_id_arg, ledger_character_id, character_uid) == (
            member_id,
            character_id,
            character.character_uid,
        )
        return "run-1" if run_available else None

    async def no_turn(*args, **kwargs):
        return None

    monkeypatch.setattr("app.services.character.chat_svc.journey_stage", no_remote_stage)
    monkeypatch.setattr("app.services.character_chat.service.chat_svc.ensure_run", ensure_run)
    monkeypatch.setattr("app.services.character_chat.service.chat_svc.send_turn", no_turn)

    with pytest.raises(HTTPException) as exc_info:
        await send_message(
            db,
            member_id=member_id,
            character_ref="vivian",
            message="안녕!",
            chat_client=UnexpectedChatClient(),
            planner=_planner_off(),
        )

    assert exc_info.value.status_code == 502
    assert exc_info.value.detail["code"] == "CHAT_DELEGATION_UNAVAILABLE"
    assert exc_info.value.detail["retryable"] is True
    history_count = await db.scalar(select(func.count()).select_from(ChattingHistory))
    assert history_count == 0
