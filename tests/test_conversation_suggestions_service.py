"""추천 답변 서비스 계약 (G13).

소유권은 원장에서 읽기 전용으로 확인하고, chat-svc 에 저장된 READY terminal 에서 정확한
basedOnTurnNo 를 얻는다. upstream 은 전부 대역 transport 로 대체한다 — 이 파일은 네트워크도
LLM 도 부르지 않는다.
"""

from __future__ import annotations

import asyncio
import time
import unicodedata

import pytest
from app.errors import DomainError
from sqlalchemy import func, select

from app.models.character.character import Character
from app.models.chatting.chat_stream_turn import ChatStreamTurn
from app.models.chatting.chatting_history import ChattingHistory
from app.models.chatting.chatting_room import ChattingRoom
from app.models.chatting.video_chatting import VideoChatting
from app.models.member.member import Member
from app.models.member.member_character import MemberCharacter
from app.services.character import chat_svc
from app.services.character.chat_svc_http import ChatSvcRest
from app.services.chat_stream.ledger import ChatStreamLedger
from app.services.chat_stream.types import StreamOperationKind
from app.services.conversation import reply_suggestions as service
from tests.chat_clients import current_chat, install_chat, same_chat

PATH_SUFFIX = "/reply-suggestions"


class _StubResponse:
    def __init__(self, status_code: int, payload: object):
        self.status_code = status_code
        self._payload = payload

    def json(self):
        if isinstance(self._payload, Exception):
            raise self._payload
        return self._payload


def _response(value):
    if value is None:
        return None
    status_code, payload = value
    return _StubResponse(status_code, payload)


class _FakeRest:
    """공유 transport 대역. 경로와 timeout 을 기록하고 정해 둔 응답을 돌려준다."""

    def __init__(self, *, generation=None, internal=None, generation_delay=0.0,
                 internal_delay=0.0):
        self.generation = generation
        self.internal = internal
        self.generation_delay = generation_delay
        self.internal_delay = internal_delay
        self.calls = []

    async def get(self, path, *, member_id, timeout=None):
        self.calls.append(("GET", path, timeout))
        if PATH_SUFFIX in path:
            if self.internal_delay:
                await asyncio.sleep(self.internal_delay)
            return _response(self.internal)
        if self.generation_delay:
            await asyncio.sleep(self.generation_delay)
        return _response(self.generation)

    async def post(self, path, *, member_id, json, timeout=None, extra_headers=None):
        self.calls.append(("POST", path, json, timeout))
        if self.internal_delay:
            await asyncio.sleep(self.internal_delay)
        return _response(self.internal)


@pytest.fixture
def install_rest(monkeypatch):
    def _install(**kwargs) -> _FakeRest:
        fake = _FakeRest(**kwargs)
        install_chat(monkeypatch, same_chat(fake))
        return fake

    return _install


async def _seed(db, *, nickname="owner", handle="char-owner"):
    member = Member(nickname=nickname)
    character = Character(name="캐릭터", handle=handle)
    member_character = MemberCharacter(member=member, character=character)
    room = ChattingRoom(
        member=member, character=character, member_character=member_character
    )
    db.add(room)
    await db.flush()
    return member, character, room


async def _admit(
    db, *, member_id, character_id, room_id, client_message_id="client-1",
    user_message="안녕", operation_kind=StreamOperationKind.MESSAGE, run_id="run-1",
):
    result = await ChatStreamLedger.admit(
        db,
        member_id=member_id,
        character_id=character_id,
        chatting_room_id=room_id,
        client_message_id=client_message_id,
        user_message=user_message,
        operation_kind=operation_kind,
    )
    if run_id is not None:
        await ChatStreamLedger.bind_run(db, turn_id=result.turn.id, run_id=run_id)
    await db.commit()
    return result.turn.id


async def _bind_attempt(
    db, *, turn_id, job_id="job-1", attempt=1, execution_mode="worker",
    status="completed",
):
    turn = await db.get(ChatStreamTurn, turn_id)
    turn.generation_job_id = job_id
    turn.generation_attempt = attempt
    turn.execution_mode = execution_mode
    turn.status = status
    await db.commit()
    return turn


async def _ready_turn(
    db, *, nickname="owner", handle="char-owner",
    operation_kind=StreamOperationKind.MESSAGE, user_message="안녕",
    client_message_id="client-1", run_id="run-1", status="completed", bind=True,
):
    member, character, room = await _seed(db, nickname=nickname, handle=handle)
    turn_id = await _admit(
        db,
        member_id=member.id,
        character_id=character.id,
        room_id=room.id,
        client_message_id=client_message_id,
        user_message=user_message,
        operation_kind=operation_kind,
        run_id=run_id,
    )
    if bind:
        await _bind_attempt(db, turn_id=turn_id, status=status)
    return member, character, turn_id


def _generation_body(
    *, run_id="run-1", client_message_id="client-1", user_message="안녕", turn_no=1,
    attempt=1, job_id="job-1", execution_mode="worker", status="ready",
    event_type="output_ready",
):
    terminal = None
    if event_type is not None:
        terminal = {
            "eventId": 9,
            "eventType": event_type,
            "occurredAt": "2026-09-20T00:00:00Z",
            "data": {"turnNo": turn_no, "segments": [{"segmentId": "s-1", "text": "응"}]},
        }
    return {
        "runId": run_id,
        "clientMessageId": client_message_id,
        "generationJobId": job_id,
        "turnNo": turn_no,
        "attempt": attempt,
        "executionMode": execution_mode,
        "status": status,
        "userMessage": user_message,
        "terminal": terminal,
    }


def _internal_body(
    *, run_id="run-1", based_on_turn_no=1, status="ready", suggestion_set_id="set-1",
    suggestions=None, reason_code=None, retry_after_ms=None,
):
    if suggestions is None:
        suggestions = [
            {"id": "s-1", "text": "첫 번째"},
            {"id": "s-2", "text": "두 번째"},
            {"id": "s-3", "text": "세 번째"},
        ]
    return {
        "runId": run_id,
        "basedOnTurnNo": based_on_turn_no,
        "status": status,
        "suggestionSetId": suggestion_set_id,
        "suggestions": suggestions,
        "reasonCode": reason_code,
        "retryAfterMs": retry_after_ms,
    }


async def _call(db, *, member_id, character_ref, turn_id, method="POST", enabled=True):
    return await service.suggestions_for_turn(
        current_chat(),
        db,
        member_id=member_id,
        character_ref=character_ref,
        turn_id=turn_id,
        method=method,
        enabled=enabled,
    )


async def _error_code(db, **kwargs):
    with pytest.raises(DomainError) as info:
        await _call(db, **kwargs)
    assert isinstance(info.value.detail, dict)
    return info.value.detail["code"], info.value.detail["retryable"]


async def _row_counts(db):
    counts = {}
    for label, model in (
        ("room", ChattingRoom),
        ("call", VideoChatting),
        ("turn", ChatStreamTurn),
        ("history", ChattingHistory),
    ):
        counts[label] = await db.scalar(select(func.count()).select_from(model))
    return counts


def test_internal_path_quotes_run_and_carries_turn_no():
    assert ChatSvcRest.reply_suggestions_path("run/1") == (
        "/v1/runs/run%2F1/reply-suggestions"
    )
    assert ChatSvcRest.reply_suggestions_path("run/1", 0) == (
        "/v1/runs/run%2F1/reply-suggestions?basedOnTurnNo=0"
    )


async def test_flag_off_returns_disabled_after_ownership_without_upstream(
    db, install_rest
):
    member, character, turn_id = await _ready_turn(db)
    fake = install_rest()

    status_code, payload = await _call(
        db, member_id=member.id, character_ref=character.handle, turn_id=turn_id,
        enabled=False,
    )

    assert status_code == 200
    assert payload == {
        "turnId": turn_id,
        "runId": "run-1",
        "basedOnTurnNo": None,
        "status": "disabled",
        "suggestionSetId": None,
        "suggestions": [],
        "reasonCode": None,
        "retryAfterMs": None,
    }
    assert fake.calls == []


async def test_girlfriend_stage_returns_disabled_without_upstream(db, install_rest):
    member, character, turn_id = await _ready_turn(db)
    relation = await db.scalar(
        select(MemberCharacter).where(
            MemberCharacter.member_id == member.id,
            MemberCharacter.character_id == character.id,
        )
    )
    relation.cleared_stage_count = 3
    await db.commit()
    fake = install_rest(
        generation=(200, _generation_body()), internal=(200, _internal_body())
    )

    status_code, payload = await _call(
        db, member_id=member.id, character_ref=character.handle, turn_id=turn_id
    )

    assert status_code == 200
    assert payload["status"] == "disabled"
    assert payload["suggestions"] == []
    assert payload["basedOnTurnNo"] is None
    assert fake.calls == []


async def test_before_girlfriend_stage_still_returns_suggestions(db, install_rest):
    member, character, turn_id = await _ready_turn(db)
    relation = await db.scalar(
        select(MemberCharacter).where(
            MemberCharacter.member_id == member.id,
            MemberCharacter.character_id == character.id,
        )
    )
    relation.cleared_stage_count = 2
    await db.commit()
    install_rest(generation=(200, _generation_body()), internal=(200, _internal_body()))

    _, payload = await _call(
        db, member_id=member.id, character_ref=character.handle, turn_id=turn_id
    )

    assert payload["status"] == "ready"
    assert len(payload["suggestions"]) == 3


async def test_flag_off_still_hides_other_owners_turn(db, install_rest):
    member, character, turn_id = await _ready_turn(db)
    other = Member(nickname="intruder")
    db.add(other)
    await db.commit()
    fake = install_rest()

    code, _ = await _error_code(
        db, member_id=other.id, character_ref=character.handle, turn_id=turn_id,
        enabled=False,
    )

    assert code == "TURN_NOT_FOUND"
    assert fake.calls == []


async def test_unknown_character_reference_is_404_without_upstream(db, install_rest):
    member, character, turn_id = await _ready_turn(db)
    fake = install_rest()

    code, retryable = await _error_code(
        db, member_id=member.id, character_ref="no-such-handle", turn_id=turn_id
    )

    assert code == "TURN_NOT_FOUND"
    assert retryable is False
    assert fake.calls == []


async def test_other_character_turn_is_404_without_upstream(db, install_rest):
    member, character, turn_id = await _ready_turn(db)
    await _seed(db, nickname="other", handle="char-other")
    await db.commit()
    fake = install_rest()

    code, _ = await _error_code(
        db, member_id=member.id, character_ref="char-other", turn_id=turn_id
    )

    assert code == "TURN_NOT_FOUND"
    assert fake.calls == []


async def test_unbound_turn_is_404_without_upstream(db, install_rest):
    member, character, turn_id = await _ready_turn(db, run_id=None, bind=False)
    fake = install_rest()

    code, _ = await _error_code(
        db, member_id=member.id, character_ref=character.handle, turn_id=turn_id
    )

    assert code == "TURN_NOT_FOUND"
    assert fake.calls == []


async def test_missing_turn_is_404_without_upstream(db, install_rest):
    member, character, _ = await _ready_turn(db)
    fake = install_rest()

    code, _ = await _error_code(
        db, member_id=member.id, character_ref=character.handle,
        turn_id="00000000-0000-0000-0000-000000000000",
    )

    assert code == "TURN_NOT_FOUND"
    assert fake.calls == []


async def test_numeric_character_reference_resolves(db, install_rest):
    member, character, turn_id = await _ready_turn(db)
    install_rest(
        generation=(200, _generation_body()), internal=(200, _internal_body())
    )

    status_code, payload = await _call(
        db, member_id=member.id, character_ref=str(character.id), turn_id=turn_id
    )

    assert status_code == 200
    assert payload["runId"] == "run-1"


async def test_unsupported_method_is_rejected(db, install_rest):
    member, character, turn_id = await _ready_turn(db)
    install_rest()

    code, _ = await _error_code(
        db, member_id=member.id, character_ref=character.handle, turn_id=turn_id,
        method="PUT",
    )

    assert code == "INVALID_REQUEST"


@pytest.mark.parametrize(
    ("operation_kind", "user_message", "turn_no"),
    [
        (StreamOperationKind.MESSAGE, "안녕", 1),
        (StreamOperationKind.OPENING, "", 0),
    ],
)
async def test_ready_path_returns_three_suggestions_without_writing_rows(
    db, install_rest, operation_kind, user_message, turn_no
):
    member, character, turn_id = await _ready_turn(
        db, operation_kind=operation_kind, user_message=user_message,
        handle=f"char-{turn_no}",
    )
    body = _generation_body(
        user_message=None if turn_no == 0 else user_message, turn_no=turn_no
    )
    fake = install_rest(
        generation=(200, body),
        internal=(200, _internal_body(based_on_turn_no=turn_no)),
    )
    before = await _row_counts(db)
    turn_before = await db.get(ChatStreamTurn, turn_id)
    snapshot = (
        turn_before.status,
        turn_before.chat_svc_run_id,
        turn_before.updated_at,
        turn_before.last_event_id,
    )

    status_code, payload = await _call(
        db, member_id=member.id, character_ref=character.handle, turn_id=turn_id
    )

    assert status_code == 200
    assert payload == {
        "turnId": turn_id,
        "runId": "run-1",
        "basedOnTurnNo": turn_no,
        "status": "ready",
        "suggestionSetId": "set-1",
        "suggestions": [
            {"id": "s-1", "text": "첫 번째"},
            {"id": "s-2", "text": "두 번째"},
            {"id": "s-3", "text": "세 번째"},
        ],
        "reasonCode": None,
        "retryAfterMs": None,
    }
    assert fake.calls[0][:2] == (
        "GET", "/v1/runs/run-1/generation?clientMessageId=client-1",
    )
    # POST 는 turnNo 를 query 가 아니라 body 로 보낸다.
    assert fake.calls[1][:3] == (
        "POST", "/v1/runs/run-1/reply-suggestions", {"basedOnTurnNo": turn_no},
    )
    # 각 upstream 요청은 전체 2초 예산의 남은 시간만 받는다.
    for call in fake.calls:
        assert 0 < call[-1] <= service.TOTAL_BUDGET_SECONDS
    assert await _row_counts(db) == before
    turn_after = await db.get(ChatStreamTurn, turn_id)
    assert (
        turn_after.status,
        turn_after.chat_svc_run_id,
        turn_after.updated_at,
        turn_after.last_event_id,
    ) == snapshot


async def test_post_sends_turn_no_in_body_and_generating_returns_202(db, install_rest):
    member, character, turn_id = await _ready_turn(db)
    fake = install_rest(
        generation=(200, _generation_body()),
        internal=(200, _internal_body(
            status="generating", suggestion_set_id=None, suggestions=[],
            retry_after_ms=250,
        )),
    )

    status_code, payload = await _call(
        db, member_id=member.id, character_ref=character.handle, turn_id=turn_id,
        method="POST",
    )

    assert status_code == 202
    assert payload["status"] == "generating"
    assert payload["suggestions"] == []
    assert payload["suggestionSetId"] is None
    assert payload["retryAfterMs"] == 250
    assert fake.calls[0][:2] == (
        "GET", "/v1/runs/run-1/generation?clientMessageId=client-1",
    )
    assert fake.calls[1][:3] == (
        "POST", "/v1/runs/run-1/reply-suggestions", {"basedOnTurnNo": 1},
    )
    for call in fake.calls:
        assert 0 < call[-1] <= service.TOTAL_BUDGET_SECONDS


async def test_get_generating_stays_200(db, install_rest):
    member, character, turn_id = await _ready_turn(db)
    install_rest(
        generation=(200, _generation_body()),
        internal=(200, _internal_body(
            status="generating", suggestion_set_id=None, suggestions=[],
        )),
    )

    status_code, payload = await _call(
        db, member_id=member.id, character_ref=character.handle, turn_id=turn_id,
        method="GET",
    )

    assert status_code == 200
    assert payload["status"] == "generating"
    assert payload["retryAfterMs"] == 250


async def test_pending_local_projection_still_accepts_authoritative_ready(
    db, install_rest
):
    member, character, turn_id = await _ready_turn(db, status="streaming")
    install_rest(
        generation=(200, _generation_body()), internal=(200, _internal_body())
    )

    status_code, payload = await _call(
        db, member_id=member.id, character_ref=character.handle, turn_id=turn_id
    )

    assert status_code == 200
    assert payload["status"] == "ready"


@pytest.mark.parametrize(
    "generation",
    [
        (200, _generation_body(status="generating", event_type=None)),
        (200, _generation_body(status="failed", event_type="failed")),
        # terminal 이 아직 없다 — 아직 확정되지 않았다는 뜻이라 409 다.
        (200, _generation_body(status="ready", event_type=None)),
        (404, None),
    ],
)
async def test_missing_or_failed_terminal_is_409(db, install_rest, generation):
    member, character, turn_id = await _ready_turn(db)
    fake = install_rest(generation=generation, internal=(200, _internal_body()))

    code, retryable = await _error_code(
        db, member_id=member.id, character_ref=character.handle, turn_id=turn_id
    )

    assert code == "TURN_NOT_READY"
    assert retryable is False
    assert [call[0] for call in fake.calls] == ["GET"]


async def test_local_failed_turn_is_409(db, install_rest):
    member, character, turn_id = await _ready_turn(db, status="failed")
    fake = install_rest(
        generation=(200, _generation_body()), internal=(200, _internal_body())
    )

    code, _ = await _error_code(
        db, member_id=member.id, character_ref=character.handle, turn_id=turn_id
    )

    assert code == "TURN_NOT_READY"
    assert [call[0] for call in fake.calls] == ["GET"]


@pytest.mark.parametrize(
    "generation",
    [
        (200, _generation_body(run_id="run-other")),
        (200, _generation_body(client_message_id="client-other")),
        (200, _generation_body(user_message="다른 발화")),
        (200, _generation_body(turn_no=-1)),
        (200, _generation_body(attempt=0)),
        # opening turn 은 turn 0 이어야 한다. 1 이면 다른 턴의 terminal 을 읽은 것이다.
        (200, _generation_body(turn_no=0)),
        # message turn 은 1 이상이어야 한다.
        (200, _generation_body(turn_no=2**31)),
        (200, "not-a-dict"),
        (500, None),
        (None, None),
        (200, ValueError("invalid json")),
    ],
)
async def test_inconsistent_generation_result_is_503(db, install_rest, generation):
    member, character, turn_id = await _ready_turn(db)
    fake = install_rest(generation=generation, internal=(200, _internal_body()))

    code, retryable = await _error_code(
        db, member_id=member.id, character_ref=character.handle, turn_id=turn_id
    )

    assert code == "SUGGESTIONS_UNAVAILABLE"
    assert retryable is True
    assert [call[0] for call in fake.calls] == ["GET"]


@pytest.mark.parametrize(
    "generation",
    [
        _generation_body(job_id="job-other"),
        _generation_body(attempt=2),
        _generation_body(execution_mode="inline"),
    ],
)
async def test_job_and_attempt_binding_mismatch_is_409(db, install_rest, generation):
    member, character, turn_id = await _ready_turn(db)
    fake = install_rest(generation=(200, generation), internal=(200, _internal_body()))

    code, _ = await _error_code(
        db, member_id=member.id, character_ref=character.handle, turn_id=turn_id
    )

    assert code == "TURN_NOT_READY"
    assert [call[0] for call in fake.calls] == ["GET"]


async def test_unbound_attempt_uses_upstream_turn_no(db, install_rest):
    # opening 턴은 turn 0 이 정상이고, 로컬 attempt 가 아직 없어도 upstream READY 를 믿는다.
    member, character, turn_id = await _ready_turn(
        db, operation_kind=StreamOperationKind.OPENING, user_message="", bind=False
    )
    install_rest(
        generation=(200, _generation_body(turn_no=0, user_message=None)),
        internal=(200, _internal_body(based_on_turn_no=0)),
    )

    status_code, payload = await _call(
        db, member_id=member.id, character_ref=character.handle, turn_id=turn_id
    )

    assert status_code == 200
    assert payload["basedOnTurnNo"] == 0


async def test_total_upstream_budget_is_two_seconds(db, install_rest):
    member, character, turn_id = await _ready_turn(db)
    install_rest(
        generation=(200, _generation_body()),
        internal=(200, _internal_body()),
        generation_delay=1.5,
        internal_delay=1.5,
    )

    started = time.monotonic()
    code, retryable = await _error_code(
        db, member_id=member.id, character_ref=character.handle, turn_id=turn_id
    )
    elapsed = time.monotonic() - started

    assert code == "SUGGESTIONS_UNAVAILABLE"
    assert retryable is True
    assert elapsed < 2.5


async def test_deadline_covers_ownership_lookup(db, install_rest, monkeypatch):
    member, character, turn_id = await _ready_turn(db)
    install_rest()

    async def _stalled_owned(db_, **kwargs):
        await asyncio.sleep(5)

    monkeypatch.setattr(ChatStreamLedger, "owned", _stalled_owned)

    started = time.monotonic()
    code, retryable = await _error_code(
        db, member_id=member.id, character_ref=character.handle, turn_id=turn_id
    )
    elapsed = time.monotonic() - started

    assert code == "SUGGESTIONS_UNAVAILABLE"
    assert retryable is True
    assert elapsed < 2.5


async def test_single_slow_call_within_budget_still_succeeds(db, install_rest):
    member, character, turn_id = await _ready_turn(db)
    install_rest(
        generation=(200, _generation_body()),
        internal=(200, _internal_body()),
        generation_delay=1.2,
    )

    status_code, payload = await _call(
        db, member_id=member.id, character_ref=character.handle, turn_id=turn_id
    )

    assert status_code == 200
    assert payload["status"] == "ready"


@pytest.mark.parametrize(
    "internal",
    [
        (200, _internal_body(status="mystery")),
        (200, _internal_body(suggestion_set_id=None)),
        (200, _internal_body(suggestions=[{"id": "s-1", "text": "하나"}])),
        (200, _internal_body(suggestions=[
            {"id": "s-1", "text": "같은"},
            {"id": "s-2", "text": "같은"},
            {"id": "s-3", "text": "다른"},
        ])),
        (200, _internal_body(suggestions=[
            {"id": "s-1", "text": "가" * 81},
            {"id": "s-2", "text": "나"},
            {"id": "s-3", "text": "다"},
        ])),
        (200, _internal_body(suggestions=[
            {"id": "s-1", "text": "줄\n바꿈"},
            {"id": "s-2", "text": "나"},
            {"id": "s-3", "text": "다"},
        ])),
        (200, _internal_body(suggestions=[
            {"id": "s-1"},
            {"id": "s-2", "text": "나"},
            {"id": "s-3", "text": "다"},
        ])),
        (200, _internal_body(status="unavailable", suggestion_set_id=None,
                             suggestions=[], reason_code="RAW_PROVIDER_ERROR")),
        (200, _internal_body(based_on_turn_no=7)),
        (200, _internal_body(run_id="run-other")),
        (200, "not-a-dict"),
        (200, ValueError("invalid json")),
        (500, None),
        (422, None),
        (None, None),
    ],
)
async def test_invalid_internal_payload_is_503(db, install_rest, internal):
    member, character, turn_id = await _ready_turn(db)
    install_rest(generation=(200, _generation_body()), internal=internal)

    code, retryable = await _error_code(
        db, member_id=member.id, character_ref=character.handle, turn_id=turn_id
    )

    assert code == "SUGGESTIONS_UNAVAILABLE"
    assert retryable is True


async def test_internal_not_ready_is_409(db, install_rest):
    member, character, turn_id = await _ready_turn(db)
    install_rest(generation=(200, _generation_body()), internal=(409, None))

    code, retryable = await _error_code(
        db, member_id=member.id, character_ref=character.handle, turn_id=turn_id
    )

    assert code == "TURN_NOT_READY"
    assert retryable is False


@pytest.mark.parametrize(
    ("status", "reason_code"),
    [
        ("unavailable", "TIMEOUT"),
        ("unavailable", "INVALID_OUTPUT"),
        ("unavailable", "PROVIDER_UNAVAILABLE"),
        ("unavailable", "CONTEXT_TOO_LARGE"),
        ("unavailable", "EXECUTION_LOST"),
        ("stale", None),
        ("not_requested", None),
        ("disabled", None),
    ],
)
async def test_non_ready_statuses_are_empty_and_keep_public_reason(
    db, install_rest, status, reason_code
):
    member, character, turn_id = await _ready_turn(db)
    install_rest(
        generation=(200, _generation_body()),
        internal=(200, _internal_body(
            status=status, suggestion_set_id="set-1", suggestions=[],
            reason_code=reason_code,
        )),
    )

    status_code, payload = await _call(
        db, member_id=member.id, character_ref=character.handle, turn_id=turn_id
    )

    assert status_code == 200
    assert payload["status"] == status
    assert payload["suggestions"] == []
    assert payload["suggestionSetId"] is None
    assert payload["reasonCode"] == reason_code
    assert payload["retryAfterMs"] is None


async def test_internal_202_ready_is_returned_as_200(db, install_rest):
    member, character, turn_id = await _ready_turn(db)
    install_rest(
        generation=(200, _generation_body()), internal=(202, _internal_body())
    )

    status_code, payload = await _call(
        db, member_id=member.id, character_ref=character.handle, turn_id=turn_id
    )

    assert status_code == 200
    assert payload["status"] == "ready"


async def test_unavailable_payload_never_exposes_provider_text(db, install_rest):
    member, character, turn_id = await _ready_turn(db)
    install_rest(
        generation=(200, _generation_body()),
        internal=(200, _internal_body(
            status="unavailable", suggestion_set_id=None, suggestions=[],
            reason_code="TIMEOUT",
        )),
    )

    status_code, payload = await _call(
        db, member_id=member.id, character_ref=character.handle, turn_id=turn_id
    )

    assert status_code == 200
    assert payload["reasonCode"] == "TIMEOUT"
    assert "provider" not in repr(payload).lower()


# ── malformed 값 안전성 ───────────────────────────────────────


@pytest.mark.parametrize(
    "internal",
    [
        # unhashable 한 status·reasonCode 는 집합 membership 에서 TypeError 를 낸다 — 500 이 아니라 503 이어야 한다.
        (200, _internal_body(status=[])),
        (200, _internal_body(status={})),
        (200, _internal_body(status=["ready"])),
        (200, _internal_body(status=1)),
        (200, _internal_body(reason_code={})),
        (200, _internal_body(reason_code=[])),
        (200, _internal_body(reason_code=1)),
        (200, _internal_body(suggestion_set_id=[])),
        (200, _internal_body(suggestions={})),
        (200, _internal_body(retry_after_ms="soon")),
        (200, _internal_body(retry_after_ms=True)),
    ],
)
async def test_malformed_internal_value_shapes_are_503(db, install_rest, internal):
    member, character, turn_id = await _ready_turn(db)
    install_rest(generation=(200, _generation_body()), internal=internal)

    code, retryable = await _error_code(
        db, member_id=member.id, character_ref=character.handle, turn_id=turn_id
    )

    assert code == "SUGGESTIONS_UNAVAILABLE"
    assert retryable is True


@pytest.mark.parametrize(
    "internal",
    [
        # True == 1 이다. basedOnTurnNo 를 bool 로 돌려주면 계약 위반이다.
        (200, _internal_body(based_on_turn_no=True)),
        # False == 0 이다. turn 0 을 bool 로 흉내내도 받지 않는다.
        (200, _internal_body(based_on_turn_no=False)),
        (200, _internal_body(based_on_turn_no="1")),
    ],
)
async def test_upstream_basis_must_be_a_real_int(db, install_rest, internal):
    member, character, turn_id = await _ready_turn(db)
    install_rest(generation=(200, _generation_body()), internal=internal)

    code, _ = await _error_code(
        db, member_id=member.id, character_ref=character.handle, turn_id=turn_id
    )

    assert code == "SUGGESTIONS_UNAVAILABLE"


async def test_basis_false_is_rejected_even_for_turn_zero(db, install_rest):
    # opening 턴(basedOnTurnNo=0)이어도 bool False 는 통과하지 못한다.
    member, character, turn_id = await _ready_turn(
        db, operation_kind=StreamOperationKind.OPENING, user_message="", bind=False
    )
    install_rest(
        generation=(200, _generation_body(turn_no=0, user_message=None)),
        internal=(200, _internal_body(based_on_turn_no=False)),
    )

    code, _ = await _error_code(
        db, member_id=member.id, character_ref=character.handle, turn_id=turn_id
    )

    assert code == "SUGGESTIONS_UNAVAILABLE"


@pytest.mark.parametrize(
    ("operation_kind", "user_message", "turn_no"),
    [
        # opening 은 turn 0 이어야 한다.
        (StreamOperationKind.OPENING, "", 1),
        (StreamOperationKind.OPENING, "", 7),
        # message 는 1 이상이어야 한다.
        (StreamOperationKind.MESSAGE, "안녕", 0),
        (StreamOperationKind.MESSAGE, "안녕", -1),
    ],
)
async def test_terminal_turn_no_must_match_operation_kind(
    db, install_rest, operation_kind, user_message, turn_no
):
    member, character, turn_id = await _ready_turn(
        db,
        handle=f"char-{operation_kind.value}",
        operation_kind=operation_kind,
        user_message=user_message,
    )
    install_rest(
        generation=(200, _generation_body(
            turn_no=turn_no,
            user_message=None if operation_kind == StreamOperationKind.OPENING else user_message,
        )),
        internal=(200, _internal_body(based_on_turn_no=turn_no)),
    )

    code, _ = await _error_code(
        db, member_id=member.id, character_ref=character.handle, turn_id=turn_id
    )

    assert code == "SUGGESTIONS_UNAVAILABLE"


# ── 추천 항목 정규화 ──────────────────────────────────────────


async def test_duplicate_suggestion_ids_are_503(db, install_rest):
    member, character, turn_id = await _ready_turn(db)
    install_rest(
        generation=(200, _generation_body()),
        internal=(200, _internal_body(suggestions=[
            {"id": "same", "text": "첫 번째"},
            {"id": "same", "text": "두 번째"},
            {"id": "same", "text": "세 번째"},
        ])),
    )

    code, _ = await _error_code(
        db, member_id=member.id, character_ref=character.handle, turn_id=turn_id
    )

    assert code == "SUGGESTIONS_UNAVAILABLE"


async def test_nfd_and_nfc_texts_count_as_the_same_suggestion(db, install_rest):
    # NFD '가'(U+1100 U+1161)와 NFC '가'(U+AC00)는 정규화하면 같은 문구다.
    member, character, turn_id = await _ready_turn(db)
    install_rest(
        generation=(200, _generation_body()),
        internal=(200, _internal_body(suggestions=[
            {"id": "s-1", "text": unicodedata.normalize("NFD", "가")},
            {"id": "s-2", "text": unicodedata.normalize("NFC", "가")},
            {"id": "s-3", "text": "다른 문구"},
        ])),
    )

    code, _ = await _error_code(
        db, member_id=member.id, character_ref=character.handle, turn_id=turn_id
    )

    assert code == "SUGGESTIONS_UNAVAILABLE"


async def test_texts_are_nfc_normalized_and_stripped(db, install_rest):
    member, character, turn_id = await _ready_turn(db)
    install_rest(
        generation=(200, _generation_body()),
        internal=(200, _internal_body(suggestions=[
            {"id": "s-1", "text": "  첫 번째  "},
            {"id": "s-2", "text": unicodedata.normalize("NFD", "두 번째")},
            {"id": "s-3", "text": "  세 번째  "},
        ])),
    )

    status_code, payload = await _call(
        db, member_id=member.id, character_ref=character.handle, turn_id=turn_id
    )

    assert status_code == 200
    assert [item["text"] for item in payload["suggestions"]] == [
        "첫 번째",
        unicodedata.normalize("NFC", "두 번째"),
        "세 번째",
    ]


@pytest.mark.parametrize(
    "text",
    [
        "줄\n바꿈",
        "\n앞 개행",
        "뒤 개행\n",
        "\t탭 앞",
        "탭 뒤\t",
        "캐리지\r\n",
        "중간\u2028구분자",
        "중간\u200b폭없음",
    ],
)
async def test_control_characters_are_checked_before_stripping(
    db, install_rest, text
):
    # strip 뒤에 제어문자를 보면 앞뒤 개행·탭이 조용히 사라진다 — 원문에서 먼저 거부한다.
    member, character, turn_id = await _ready_turn(db)
    install_rest(
        generation=(200, _generation_body()),
        internal=(200, _internal_body(suggestions=[
            {"id": "s-1", "text": text},
            {"id": "s-2", "text": "두 번째"},
            {"id": "s-3", "text": "세 번째"},
        ])),
    )

    code, _ = await _error_code(
        db, member_id=member.id, character_ref=character.handle, turn_id=turn_id
    )

    assert code == "SUGGESTIONS_UNAVAILABLE"


@pytest.mark.parametrize("blank", ["   ", "\t", "\u00a0"])
async def test_whitespace_only_text_is_503(db, install_rest, blank):
    member, character, turn_id = await _ready_turn(db)
    install_rest(
        generation=(200, _generation_body()),
        internal=(200, _internal_body(suggestions=[
            {"id": "s-1", "text": blank},
            {"id": "s-2", "text": "두 번째"},
            {"id": "s-3", "text": "세 번째"},
        ])),
    )

    code, _ = await _error_code(
        db, member_id=member.id, character_ref=character.handle, turn_id=turn_id
    )

    assert code == "SUGGESTIONS_UNAVAILABLE"


# ── character_ref 파싱 ───────────────────────────────────────


@pytest.mark.parametrize("reference", ["\u00b2", "１２３", "1_0", "١٢٣", "\u2075\u00b2"])
async def test_non_ascii_numeric_reference_is_a_handle_not_an_id(
    db, install_rest, reference
):
    # str.isdigit() 은 True 지만 int() 는 못 받는 문자들. 500 없이 404 여야 한다.
    member, character, turn_id = await _ready_turn(db)
    fake = install_rest()

    code, _ = await _error_code(
        db, member_id=member.id, character_ref=reference, turn_id=turn_id
    )

    assert code == "TURN_NOT_FOUND"
    assert fake.calls == []


async def test_absurdly_long_numeric_reference_is_not_converted(db, install_rest):
    # int() 로 넘기면 CPython 의 자릿수 제한에 걸린다 — 상한을 먼저 본다.
    member, character, turn_id = await _ready_turn(db)
    fake = install_rest()

    code, _ = await _error_code(
        db, member_id=member.id, character_ref="9" * 5000, turn_id=turn_id
    )

    assert code == "TURN_NOT_FOUND"
    assert fake.calls == []


async def test_numeric_reference_beyond_int64_is_404(db, install_rest):
    member, character, turn_id = await _ready_turn(db)
    fake = install_rest()

    code, _ = await _error_code(
        db, member_id=member.id, character_ref=str(2**63), turn_id=turn_id
    )

    assert code == "TURN_NOT_FOUND"
    assert fake.calls == []


# ── 예상 밖 실패의 봉인 ───────────────────────────────────────


async def test_unexpected_db_failure_folds_to_503(db, install_rest, monkeypatch):
    member, character, turn_id = await _ready_turn(db)
    install_rest()

    async def _explode(db_, **kwargs):
        raise RuntimeError("db is on fire")

    monkeypatch.setattr(ChatStreamLedger, "owned", _explode)

    code, retryable = await _error_code(
        db, member_id=member.id, character_ref=character.handle, turn_id=turn_id
    )

    assert code == "SUGGESTIONS_UNAVAILABLE"
    assert retryable is True


async def test_unexpected_transport_failure_folds_to_503(db, install_rest, monkeypatch):
    member, character, turn_id = await _ready_turn(db)

    class _ExplodingRest:
        async def get(self, path, *, member_id, timeout=None):
            raise RuntimeError("transport is on fire")

    install_chat(monkeypatch, same_chat(_ExplodingRest()))

    code, retryable = await _error_code(
        db, member_id=member.id, character_ref=character.handle, turn_id=turn_id
    )

    assert code == "SUGGESTIONS_UNAVAILABLE"
    assert retryable is True


async def test_deliberate_http_exception_is_not_folded(db, install_rest, monkeypatch):
    member, character, turn_id = await _ready_turn(db)
    install_rest()
    from app.services.conversation.errors import ReplySuggestionsRejected

    deliberate = ReplySuggestionsRejected(418, "TEAPOT")

    async def _teapot(db_, **kwargs):
        raise deliberate

    monkeypatch.setattr(ChatStreamLedger, "owned", _teapot)

    with pytest.raises(DomainError) as info:
        await _call(
            db, member_id=member.id, character_ref=character.handle, turn_id=turn_id
        )

    assert info.value.status_code == 418
    assert info.value.detail == {"code": "TEAPOT", "retryable": False}


async def test_cancellation_is_not_folded(db, install_rest, monkeypatch):
    member, character, turn_id = await _ready_turn(db)
    install_rest()

    async def _cancelled(db_, **kwargs):
        raise asyncio.CancelledError

    monkeypatch.setattr(ChatStreamLedger, "owned", _cancelled)

    with pytest.raises(asyncio.CancelledError):
        await _call(
            db, member_id=member.id, character_ref=character.handle, turn_id=turn_id
        )


# ── generation_result timeout 전달 ───────────────────────────


async def test_generation_result_forwards_optional_timeout(monkeypatch):
    calls = []

    class _Rest:
        async def get(self, path, *, member_id, timeout=None):
            calls.append((path, member_id, timeout))
            return _StubResponse(200, {"ok": True})

    chat = same_chat(_Rest())

    assert await chat_svc.generation_result(chat, 7, "run-1", "client-1", timeout=0.75) == (
        200,
        {"ok": True},
    )
    assert calls == [
        ("/v1/runs/run-1/generation?clientMessageId=client-1", 7, 0.75)
    ]

    await chat_svc.generation_result(chat, 7, "run-1", "client-1")
    assert calls[-1] == (
        "/v1/runs/run-1/generation?clientMessageId=client-1",
        7,
        None,
    )
