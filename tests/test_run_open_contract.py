"""run 을 열지 못한 이유와 그 공개 응답(LLD-C 스트림 실패 응답 계약).

정상 진행 상태(턴 한도, 정산 대기, 열 챕터 없음)가 502 CHAT_STREAM_UNAVAILABLE(재시도
가능)로 나가면 클라이언트가 같은 메시지를 여러 번 다시 보낸다. 서비스 계층은 이유를 담은
RunOpenRejected 를 던지고, 라우트는 CHAT_STREAM_TYPED_FAILURES_ENABLED 가 켜졌을 때만
409·503 고유 코드로 바꾼다. 꺼져 있으면 응답은 예전과 바이트까지 같다.
"""

from __future__ import annotations

import json
import logging
import uuid
from types import SimpleNamespace

import httpx
import pytest
from sqlalchemy import select

from app.config import Settings, get_settings
from app.models import Character, Member, MemberCharacter
from app.models.character.character_stage import CharacterStage
from app.models.chatting.chat_stream_turn import ChatStreamTurn
from app.services.character import chat_svc, stage_catalog
from app.services.character.chat_svc_http import ChatSvcRest
from app.services.character.run_open import (
    NoChapterCause,
    RunOpenReason,
    RunOpenRejected,
    settlement_wait_timeout,
)
from app.services.chat_stream.capacity import StreamCapacity
from tests.test_conversation_stream_api import (
    FakeUpstream,
    _request,
    _seed_member_and_character,
    _stream_app,
)
from tests.test_conversation_stream_api import (
    maker as maker,  # noqa: PLC0414 -- pytest fixture registration
)
from tests.chat_clients import same_chat

CHARACTER_UID = uuid.UUID("11111111-1111-4111-8111-111111111111")
CHAPTER_UID = "22222222-2222-4222-8222-222222222222"
LEGACY_502 = b'{"detail":{"code":"CHAT_STREAM_UNAVAILABLE","retryable":true}}'


async def _value(result):
    return result


def _install(monkeypatch, handler):
    settings = Settings(
        _env_file=None,
        chat_svc_base_url="http://chat.test",
        chat_svc_internal_token="test-token",
    )
    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    monkeypatch.setattr(chat_svc, "_register_run", lambda *a: _value(True))
    monkeypatch.setattr(chat_svc, "_content_locale_for", lambda *a: _value("ko"))
    monkeypatch.setattr(chat_svc, "_voice_id_for", lambda *a, **k: _value(None))
    monkeypatch.setattr(chat_svc, "_display_name_for", lambda *a: _value(None))
    monkeypatch.setattr(
        chat_svc, "_next_chapter",
        lambda *a: _value(chat_svc._NextStage(CHAPTER_UID, None)),
    )
    return same_chat(ChatSvcRest(client, settings))


def _journey(active_run_id=None, session_status=201):
    def handler(request):
        if request.method == "GET":
            return httpx.Response(200, json={"chapters": [{"activeRunId": active_run_id}]})
        if session_status in (200, 201):
            return httpx.Response(session_status, json={"runId": "run-new"})
        return httpx.Response(session_status)

    return handler


# ─────────────────────────── 이유 판정 ───────────────────────────


async def test_unconfigured_chat_is_upstream_unavailable(monkeypatch):
    chat = same_chat(SimpleNamespace(configured=False))
    for open_run in (chat_svc.ensure_run, chat_svc.ensure_run_for_stream):
        with pytest.raises(RunOpenRejected) as error:
            await open_run(chat, 1, 1, CHARACTER_UID)
        assert error.value.reason is RunOpenReason.UPSTREAM_UNAVAILABLE


async def test_previous_settlement_still_running_is_settlement_pending(monkeypatch):
    chat = same_chat(SimpleNamespace(configured=True))
    monkeypatch.setattr(chat_svc, "await_finalize", lambda *a: _value(False))
    for open_run in (chat_svc.ensure_run, chat_svc.ensure_run_for_stream):
        with pytest.raises(RunOpenRejected) as error:
            await open_run(chat, 1, 1, CHARACTER_UID)
        assert error.value.reason is RunOpenReason.SETTLEMENT_PENDING


async def test_exhausted_run_whose_settlement_is_queued_is_chapter_ended(monkeypatch):
    queued = []

    async def enqueue(chat, member_id, character_id, run_id, **kwargs):
        queued.append((run_id, kwargs))
        return True

    chat = _install(monkeypatch, _journey(active_run_id="run-old"))
    monkeypatch.setattr(chat_svc, "_is_usable", lambda *a: _value(False))
    monkeypatch.setattr(chat_svc, "enqueue_run", enqueue)
    monkeypatch.setattr(chat_svc, "await_finalize", lambda *a: _value(False))

    with pytest.raises(RunOpenRejected) as error:
        await chat_svc._open_run(chat, 1, 1, CHARACTER_UID, prefix="test")

    assert error.value.reason is RunOpenReason.CHAPTER_ENDED
    assert error.value.run_id == "run-old"
    # 정산 예약은 그대로 한다.
    assert queued == [("run-old", {"force": True})]


async def test_unconfirmed_run_state_is_not_reported_as_chapter_ended(monkeypatch):
    """_is_usable 의 None 은 조회 실패·계약 불일치다. 정상 종료로 숨기지 않는다."""
    queued = []

    async def enqueue(chat, member_id, character_id, run_id, **kwargs):
        queued.append(run_id)
        return True

    chat = _install(monkeypatch, _journey(active_run_id="run-old"))
    monkeypatch.setattr(chat_svc, "_is_usable", lambda *a: _value(None))
    monkeypatch.setattr(chat_svc, "enqueue_run", enqueue)

    with pytest.raises(RunOpenRejected) as error:
        await chat_svc._open_run(chat, 1, 1, CHARACTER_UID, prefix="test")

    assert error.value.reason is RunOpenReason.UPSTREAM_UNAVAILABLE
    assert error.value.run_id == "run-old"
    assert queued == ["run-old"]


@pytest.mark.parametrize(
    ("status_code", "reason"),
    [
        (404, RunOpenReason.CHAPTER_UNAVAILABLE),
        (500, RunOpenReason.CHAPTER_UNAVAILABLE),
        (502, RunOpenReason.UPSTREAM_UNAVAILABLE),
        (503, RunOpenReason.UPSTREAM_UNAVAILABLE),
        (422, RunOpenReason.UPSTREAM_UNAVAILABLE),
    ],
)
async def test_session_rejection_is_classified_by_status(monkeypatch, status_code, reason):
    chat = _install(monkeypatch, _journey(session_status=status_code))

    with pytest.raises(RunOpenRejected) as error:
        await chat_svc._open_run(chat, 1, 1, CHARACTER_UID, prefix="test")

    assert error.value.reason is reason
    assert error.value.chapter_uid == CHAPTER_UID
    assert error.value.upstream_status == status_code


async def test_no_openable_chapter_carries_its_cause(monkeypatch):
    chat = _install(monkeypatch, _journey())

    async def none_left(*args):
        raise RunOpenRejected(
            RunOpenReason.NO_OPENABLE_CHAPTER, cause=NoChapterCause.ALL_COMPLETED
        )

    monkeypatch.setattr(chat_svc, "_next_chapter", none_left)
    with pytest.raises(RunOpenRejected) as error:
        await chat_svc._open_run(chat, 1, 1, CHARACTER_UID, prefix="test")
    assert error.value.reason is RunOpenReason.NO_OPENABLE_CHAPTER
    assert error.value.cause is NoChapterCause.ALL_COMPLETED


async def test_next_chapter_without_rows_is_content_not_ready(monkeypatch, db_session_factory):
    async with db_session_factory() as db:
        db.add(Member(id=5, status="active"))
        character = Character(name="빈 캐릭터", handle="empty")
        db.add(character)
        await db.commit()
        character_id = character.id
    monkeypatch.setattr("app.db.session.AsyncSessionLocal", db_session_factory)

    with pytest.raises(RunOpenRejected) as error:
        await chat_svc._next_chapter(5, character_id)

    assert error.value.reason is RunOpenReason.NO_OPENABLE_CHAPTER
    assert error.value.cause is NoChapterCause.CONTENT_NOT_READY


async def test_catalog_lookup_failure_is_not_reported_as_no_chapter(monkeypatch):
    def broken_session():
        raise RuntimeError("test storage unavailable")

    monkeypatch.setattr("app.db.session.AsyncSessionLocal", broken_session)
    with pytest.raises(RunOpenRejected) as error:
        await chat_svc._next_chapter(5, 1)
    assert error.value.reason is RunOpenReason.UPSTREAM_UNAVAILABLE


async def _character(db, *, stage_numbers, free_numbers=()):
    character = Character(name="비비안", handle=f"c-{uuid.uuid4().hex[:8]}")
    db.add(character)
    await db.flush()
    db.add_all(
        [
            CharacterStage(
                character_id=character.id, mode="MISSION",
                entry_relationship_stage="STRANGER", turn_limit=10, stage_no=number,
            )
            for number in stage_numbers
        ]
        + [
            CharacterStage(
                character_id=character.id, mode="FREE_CHAT",
                entry_relationship_stage="DATING", turn_limit=None, stage_no=number,
            )
            for number in free_numbers
        ]
    )
    await db.flush()
    return character


async def test_explain_no_next_separates_completion_from_missing_content(db):
    gated_only = await _character(db, stage_numbers=(1, 2, 3))
    assert (
        await stage_catalog.explain_no_next(db, gated_only.id, 3)
        is NoChapterCause.ALL_COMPLETED
    )
    # 단계가 마지막 챕터 번호에 못 미치는데 고를 챕터가 없으면 콘텐츠 미비다.
    assert (
        await stage_catalog.explain_no_next(db, gated_only.id, 2)
        is NoChapterCause.CONTENT_NOT_READY
    )
    empty = await _character(db, stage_numbers=())
    assert (
        await stage_catalog.explain_no_next(db, empty.id, 0)
        is NoChapterCause.CONTENT_NOT_READY
    )


async def test_completed_member_without_free_chapter_is_all_completed(
    monkeypatch, db_session_factory
):
    async with db_session_factory() as db:
        db.add(Member(id=6, status="active"))
        character = await _character(db, stage_numbers=(1, 2, 3))
        db.add(MemberCharacter(member_id=6, character_id=character.id, cleared_stage_count=3))
        await db.commit()
        character_id = character.id
    monkeypatch.setattr("app.db.session.AsyncSessionLocal", db_session_factory)

    with pytest.raises(RunOpenRejected) as error:
        await chat_svc._next_chapter(6, character_id)
    assert error.value.cause is NoChapterCause.ALL_COMPLETED


async def test_rejection_survives_async_context_managers():
    """contextlib 은 지나가는 예외의 __traceback__ 을 다시 대입한다. frozen 이면 깨진다."""
    import contextlib

    @contextlib.asynccontextmanager
    async def scope():
        yield

    with pytest.raises(RunOpenRejected):
        async with scope():
            raise RunOpenRejected(RunOpenReason.CHAPTER_ENDED, run_id="run-1")


def test_settlement_wait_is_short_only_with_the_flag(monkeypatch):
    get_settings.cache_clear()
    try:
        assert settlement_wait_timeout() == get_settings().chat_svc_turn_timeout_seconds
        monkeypatch.setenv("CHAT_STREAM_TYPED_FAILURES_ENABLED", "true")
        monkeypatch.setenv("SETTLEMENT_WAIT_SECONDS", "2.5")
        get_settings.cache_clear()
        assert settlement_wait_timeout() == 2.5
    finally:
        get_settings.cache_clear()


# ─────────────────────────── 공개 응답 ───────────────────────────

REJECTIONS = {
    "chapter_ended": RunOpenRejected(RunOpenReason.CHAPTER_ENDED, run_id="run-old"),
    "settlement_pending": RunOpenRejected(RunOpenReason.SETTLEMENT_PENDING),
    "no_chapter": RunOpenRejected(
        RunOpenReason.NO_OPENABLE_CHAPTER, cause=NoChapterCause.ALL_COMPLETED
    ),
    "chapter_unavailable": RunOpenRejected(
        RunOpenReason.CHAPTER_UNAVAILABLE, chapter_uid=CHAPTER_UID, upstream_status=404
    ),
    "upstream": RunOpenRejected(RunOpenReason.UPSTREAM_UNAVAILABLE, upstream_status=503),
}

TYPED = {
    "chapter_ended": (
        409, {"code": "CHAPTER_ENDED", "retryable": False, "runId": "run-old"}, None,
    ),
    "settlement_pending": (
        409, {"code": "SETTLEMENT_PENDING", "retryable": True}, "5",
    ),
    "no_chapter": (
        409,
        {"code": "NO_OPENABLE_CHAPTER", "retryable": False, "cause": "ALL_COMPLETED"},
        None,
    ),
    "chapter_unavailable": (
        503, {"code": "CHAPTER_UNAVAILABLE", "retryable": False}, None,
    ),
    "upstream": (502, {"code": "CHAT_STREAM_UNAVAILABLE", "retryable": True}, None),
}

MESSAGE_PATH = "/api/v1/conversations/luna/messages:stream"
OPENING_PATH = "/api/v1/conversations/luna/opening:stream"


def _comparable_headers(response):
    volatile = {"date", "x-request-id"}
    return sorted((k, v) for k, v in response.headers.items() if k not in volatile)


async def _post(monkeypatch, maker, path, failure, *, typed, client_message_id="c-1"):
    async def open_run(*args):
        if failure is None:
            return None
        raise failure

    for name in ("ensure_run", "ensure_run_for_stream"):
        monkeypatch.setattr(chat_svc, name, open_run)
    if typed:
        monkeypatch.setenv("CHAT_STREAM_TYPED_FAILURES_ENABLED", "true")
    else:
        monkeypatch.delenv("CHAT_STREAM_TYPED_FAILURES_ENABLED", raising=False)
    upstream = FakeUpstream([])
    app, settings = _stream_app(
        monkeypatch, upstream=upstream, capacity=StreamCapacity(limit=1),
        session_factory=maker,
    )
    try:
        body = {} if path == OPENING_PATH else {
            "message": "hello", "client_message_id": client_message_id,
        }
        response = await _request(app, "POST", path, json=body)
    finally:
        settings.cache_clear()
    assert upstream.message_calls == []
    return response


@pytest.mark.parametrize("path", [MESSAGE_PATH, OPENING_PATH])
@pytest.mark.parametrize("name", sorted(REJECTIONS))
async def test_flag_off_keeps_the_legacy_502_bytes(monkeypatch, maker, caplog, path, name):
    await _seed_member_and_character(maker)
    legacy = await _post(monkeypatch, maker, path, None, typed=False, client_message_id="c-0")
    with caplog.at_level(logging.INFO, logger="app.api.routes.conversation_stream"):
        response = await _post(monkeypatch, maker, path, REJECTIONS[name], typed=False)

    assert response.status_code == legacy.status_code == 502
    assert response.content == legacy.content
    # 옛 본문(LEGACY_502)은 detail 하나였다. 이제 맨 위 code·message 가 더 붙고 detail 은 그대로다.
    assert response.json()["detail"] == json.loads(LEGACY_502)["detail"]
    assert _comparable_headers(response) == _comparable_headers(legacy)
    # 이유는 로그에만 남는다.
    reason = REJECTIONS[name].reason.value
    assert any(
        record.getMessage().startswith(f"chat_stream.open_rejected reason={reason} ")
        for record in caplog.records
    )


@pytest.mark.parametrize("path", [MESSAGE_PATH, OPENING_PATH])
@pytest.mark.parametrize("name", sorted(REJECTIONS))
async def test_flag_on_maps_each_reason_to_its_contract(monkeypatch, maker, path, name):
    await _seed_member_and_character(maker)
    response = await _post(monkeypatch, maker, path, REJECTIONS[name], typed=True)

    status_code, detail, retry_after = TYPED[name]
    assert response.status_code == status_code
    assert response.json()["detail"] == detail
    assert response.headers.get("retry-after") == retry_after


async def test_rejected_message_leaves_no_unbound_pending_turn(monkeypatch, maker):
    await _seed_member_and_character(maker)
    response = await _post(
        monkeypatch, maker, MESSAGE_PATH, REJECTIONS["chapter_ended"], typed=True,
        client_message_id="c-pending",
    )
    assert response.status_code == 409
    async with maker() as session:
        pending = await session.scalar(
            select(ChatStreamTurn).where(ChatStreamTurn.client_message_id == "c-pending")
        )
    assert pending is None


@pytest.mark.parametrize(
    ("name", "level"),
    [
        ("chapter_ended", logging.INFO),
        ("settlement_pending", logging.INFO),
        ("no_chapter", logging.INFO),
        ("chapter_unavailable", logging.WARNING),
        ("upstream", logging.WARNING),
    ],
)
def test_open_rejected_log_level_and_fields(caplog, name, level):
    from app.api.routes.conversation_stream import _log_run_open_rejected

    with caplog.at_level(logging.INFO, logger="app.api.routes.conversation_stream"):
        _log_run_open_rejected(REJECTIONS[name])
    record = next(
        r for r in caplog.records if r.getMessage().startswith("chat_stream.open_rejected")
    )
    assert record.levelno == level
    message = record.getMessage()
    for field in ("reason=", "run=", "chapter=", "upstream_status="):
        assert field in message

