"""확정 turn 하나의 추천 답변 조회·요청. 대화 상태는 읽기만 한다.

이 경로는 브라우저가 직접 부르는 공개 API 의 뒤에서 chat-svc 를 중계한다. 네 가지를 지킨다.

- 읽기 전용 소유권. 원장에서 member·character·run binding 을 확인만 한다. room·call·run·user
  turn 을 만들지 않는다(resolve_stream_context, ensure_run, _get_or_create_room 금지).
- 기준 turnNo 의 권위. public 원장에는 turn_no 컬럼이 없다. chat-svc 의 유한 generation 조회가
  돌려주는 READY terminal 이 그 요청에 저장된 정확한 turnNo 이며, 현재 run 의 턴 번호로
  대신하지 않는다. terminal 모양 검증은 stream retrieval 과 같은 판정(_terminal_frame)을 쓴다.
- 하나의 예산. 소유권 조회부터 두 upstream 호출까지 전부 하나의 asyncio.timeout(2.0) 안에
  있다. DB lock 대기로 route slot 을 무한정 점유하지 않는다.
- 실패는 안정된 코드로만 나간다 — raw provider 본문·프롬프트·model 이름은 응답에 싣지 않는다.
  의도한 거절(`ReplySuggestionsRejected`)과 CancelledError 는 그대로 통과시키고, 그 밖의 예상 밖 예외(DB·transport·
  어댑터 실패)는 503 SUGGESTIONS_UNAVAILABLE 로 접는다.
"""

from __future__ import annotations

from app.services.character.chat_svc_http import ChatSvcClients
import asyncio
import json
import time
from collections.abc import AsyncIterator
import unicodedata
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.schemas.reply_suggestions import (
    GENERATING_RETRY_AFTER_MS,
    MAX_SUGGESTION_LENGTH,
    SUGGESTION_COUNT,
)
from app.models.character.character import Character
from app.models.chatting.chat_stream_turn import ChatStreamTurn
from app.services.character import chat_svc
from app.services.character.relationship import GIRLFRIEND_STAGE, get_stage
from app.services.character.chat_svc_http import ChatSvcRest
from app.services.chat_stream.ledger import ChatStreamLedger
from app.services.chat_stream.retrieval import _terminal_frame
from app.services.chat_stream.types import StreamTurnStatus
from app.services.conversation.errors import ReplySuggestionsRejected

TOTAL_BUDGET_SECONDS = 2.0
_READY = "ready"
_GENERATING = "generating"
_RETRY_AFTER_MS = GENERATING_RETRY_AFTER_MS
_SUGGESTION_COUNT = SUGGESTION_COUNT
_MAX_TEXT_LENGTH = MAX_SUGGESTION_LENGTH
_MIN_TEXT_LENGTH = 1
_MAX_TURN_NO = 2**31 - 1
_MAX_CHARACTER_ID = 2**63 - 1
# int64 최대는 19자리다. 이보다 긴 문자열은 int() 로 넘기지 않는다 — CPython 3.11+ 는
# 4300자리에서 ValueError 를 던지지만 그 전까지는 거대한 정수를 만든다.
_MAX_ID_DIGITS = 19
# 남은 시간이 이보다 짧으면 그 값을 그대로 넘기지 않는다 — httpx 가 0 이하 timeout 을
# "무한"으로 해석하는 구현에 기대지 않고 즉시 실패시키기 위한 바닥값이다.
_MIN_REMAINING_SECONDS = 0.05

_PUBLIC_STATUSES = frozenset(
    {"not_requested", "generating", "ready", "disabled", "stale", "unavailable"}
)
_PUBLIC_REASON_CODES = frozenset(
    {"TIMEOUT", "INVALID_OUTPUT", "PROVIDER_UNAVAILABLE", "CONTEXT_TOO_LARGE", "EXECUTION_LOST"}
)
# Cc·Cf·Cs·Zl·Zp — 제어문자·서식문자·서로게이트·줄 구분자. 추천 문구는 한 줄 입력창에
# 들어가므로 문자열 중간의 U+2028/U+2029 도 거부한다.
_FORBIDDEN_CATEGORIES = frozenset({"Cc", "Cf", "Cs", "Zl", "Zp"})


class _MalformedUpstream(ValueError):
    """chat-svc 가 계약에 없는 모양을 돌려줬다. 그대로 503 으로 바뀐다."""


def _not_found() -> ReplySuggestionsRejected:
    return ReplySuggestionsRejected(404, "TURN_NOT_FOUND")


def _invalid_request() -> ReplySuggestionsRejected:
    return ReplySuggestionsRejected(422, "INVALID_REQUEST")


def _not_ready() -> ReplySuggestionsRejected:
    return ReplySuggestionsRejected(409, "TURN_NOT_READY")


def _unavailable() -> ReplySuggestionsRejected:
    return ReplySuggestionsRejected(503, "SUGGESTIONS_UNAVAILABLE")


async def require_empty_body(chunks: AsyncIterator[bytes]) -> None:
    """POST 본문은 1KiB 안의 빈 JSON 객체(`{}`)여야 한다. 1초 안에 다 와야 한다."""
    try:
        raw = bytearray()
        async with asyncio.timeout(1):
            async for chunk in chunks:
                raw.extend(chunk)
                if len(raw) > 1024:
                    raise ReplySuggestionsRejected(413, "REQUEST_TOO_LARGE")
        if json.loads(raw) != {}:
            raise _invalid_request()
    except (ValueError, UnicodeError) as exc:
        raise _invalid_request() from exc
    except TimeoutError as exc:
        raise ReplySuggestionsRejected(408, "REQUEST_TIMEOUT") from exc


class _Budget:
    """전체 deadline 안에서 남은 시간. 각 upstream 요청은 남은 시간만 쓴다."""

    def __init__(self, seconds: float) -> None:
        self._deadline = time.monotonic() + seconds

    def remaining(self) -> float:
        return max(self._deadline - time.monotonic(), _MIN_REMAINING_SECONDS)


@dataclass(frozen=True, slots=True)
class _Upstream:
    status: str
    suggestion_set_id: str | None
    suggestions: tuple[dict[str, str], ...]
    reason_code: str | None
    retry_after_ms: int | None


# ── 소유권 (읽기 전용) ────────────────────────────────────────


def _ascii_decimal(value: str) -> int | None:
    """순수 ASCII 십진수만 id 후보로 본다.

    str.isdigit() 은 '²'·'１２３' 같은 문자에도 True 를 돌려주는데 int() 는 그중 일부만
    받아들인다 — isdigit 통과 뒤 int() 가 ValueError 로 터지면 500 이 된다. ascii 여부와
    자릿수 상한을 먼저 본다. 아니면 None 을 돌려 handle 로 취급한다.
    """
    if not value or len(value) > _MAX_ID_DIGITS:
        return None
    if not value.isascii() or not value.isdigit():
        return None
    return int(value)


async def _character_id(db: AsyncSession, character_ref: str) -> int | None:
    """character_ref 를 id 로 푼다. 없으면 None — 호출부가 404 로 바꾼다."""
    if not isinstance(character_ref, str) or not character_ref:
        return None
    numeric = _ascii_decimal(character_ref)
    if numeric is not None:
        if numeric > _MAX_CHARACTER_ID:
            return None
        identity = Character.id == numeric
    else:
        identity = Character.handle == character_ref
    return await db.scalar(select(Character.id).where(identity))


async def _owned_turn(
    db: AsyncSession, *, member_id: int, character_ref: str, turn_id: str
) -> ChatStreamTurn:
    """소유가 확인된 turn. run binding 이 없으면 chat-svc 에 물어볼 수 없으므로 404 다."""
    if not isinstance(turn_id, str) or not turn_id:
        raise _not_found()
    character_id = await _character_id(db, character_ref)
    if character_id is None:
        raise _not_found()
    turn = await ChatStreamLedger.owned(
        db, turn_id=turn_id, member_id=member_id, character_id=character_id
    )
    if turn is None or not turn.chat_svc_run_id:
        raise _not_found()
    return turn


# ── 기준 응답의 terminal 검증 ────────────────────────────────


def _based_on_turn_no(
    turn: ChatStreamTurn, status_code: int | None, body: object
) -> int:
    """저장된 READY terminal 에서 정확한 basedOnTurnNo 를 읽는다.

    모양 판정은 stream retrieval 의 _terminal_frame 하나로 모은다 — 같은 payload 를 두
    곳에서 다르게 해석하면 어느 한쪽만 통과하는 조합이 생긴다.

    404 는 "그 요청의 terminal 이 아직 없다"는 뜻이라 409 로 돌린다(클라이언트는 숨긴다).
    terminal 이 없거나 아직 확정 전인 경우도 409 다. 다른 비정상 상태·모순된 payload 는
    503 — 우리가 고칠 수 없는 의존 실패다.
    """
    if status_code == 404:
        raise _not_ready()
    if status_code != 200 or not isinstance(body, dict):
        raise _unavailable()
    try:
        frame_result = _terminal_frame(turn, body)
    except ValueError as exc:
        raise _unavailable() from exc
    if frame_result is None:
        # terminal 이 아직 없다 — 생성 중이거나 실패 전이다. 클라이언트는 기다린다.
        raise _not_ready()

    frame, _occurred_at, execution_mode = frame_result
    if frame.event != "output_ready":
        # 확정된 결과가 실패다. 추천 답변을 만들 기준 응답이 없다.
        raise _not_ready()
    turn_no = frame.data.get("turnNo")
    if (
        isinstance(turn_no, bool)
        or not isinstance(turn_no, int)
        or not 0 <= turn_no <= _MAX_TURN_NO
    ):
        raise _unavailable()
    # opening 은 turn 0, message 는 1 이상이다. 어긋나면 다른 턴의 terminal 을 읽은 것이다.
    if (turn.operation_kind == "opening" and turn_no != 0) or (
        turn.operation_kind == "message" and turn_no <= 0
    ):
        raise _unavailable()

    if turn.status == StreamTurnStatus.FAILED.value:
        raise _not_ready()
    # 로컬에 이미 고정된 attempt identity 가 있으면 그 값이 권위다. 아직 투영 전(pending)인
    # 구간에서는 chat-svc 의 READY terminal 을 그대로 믿는다.
    if (
        (
            turn.generation_job_id is not None
            and turn.generation_job_id != frame.generation_job_id
        )
        or (turn.generation_attempt and turn.generation_attempt != frame.attempt)
        or (turn.execution_mode is not None and turn.execution_mode != execution_mode.value)
    ):
        raise _not_ready()
    return turn_no


# ── internal 응답 정리 ───────────────────────────────────────


def _forbidden_characters(text: str) -> bool:
    return any(unicodedata.category(char) in _FORBIDDEN_CATEGORIES for char in text)


def _parse_upstream(body: object, *, run_id: str, based_on_turn_no: int) -> _Upstream:
    if not isinstance(body, dict):
        raise _MalformedUpstream("payload is not an object")
    if body.get("runId") != run_id:
        raise _MalformedUpstream("run identity conflicts")
    echo = body.get("basedOnTurnNo")
    # True == 1 이므로 bool 을 먼저 걷어낸다. 아니면 basedOnTurnNo=true 가 1 을 통과한다.
    if isinstance(echo, bool) or not isinstance(echo, int) or echo != based_on_turn_no:
        raise _MalformedUpstream("turn identity conflicts")
    status = body.get("status")
    # status=[] 처럼 unhashable 한 값은 집합 membership 에서 TypeError 로 터진다 — 먼저 타입을 본다.
    if not isinstance(status, str) or status not in _PUBLIC_STATUSES:
        raise _MalformedUpstream("unknown status")
    reason_code = body.get("reasonCode")
    if reason_code is not None and (
        not isinstance(reason_code, str) or reason_code not in _PUBLIC_REASON_CODES
    ):
        raise _MalformedUpstream("unknown reason code")
    set_id = body.get("suggestionSetId")
    if set_id is not None and (not isinstance(set_id, str) or not set_id):
        raise _MalformedUpstream("invalid set id")
    retry_after_ms = body.get("retryAfterMs")
    if retry_after_ms is not None and (
        isinstance(retry_after_ms, bool)
        or not isinstance(retry_after_ms, int)
        or retry_after_ms < 0
    ):
        raise _MalformedUpstream("invalid retry hint")
    raw_items = body.get("suggestions")
    if not isinstance(raw_items, list):
        raise _MalformedUpstream("suggestions must be a list")

    if status != _READY:
        if raw_items:
            raise _MalformedUpstream("non-ready set must be empty")
        return _Upstream(
            status=status,
            suggestion_set_id=None,
            suggestions=(),
            reason_code=reason_code,
            retry_after_ms=_RETRY_AFTER_MS if status == _GENERATING else None,
        )

    if set_id is None:
        raise _MalformedUpstream("ready set requires an id")
    items: list[dict[str, str]] = []
    for item in raw_items:
        if not isinstance(item, dict):
            raise _MalformedUpstream("suggestion item is not an object")
        item_id = item.get("id")
        text = item.get("text")
        if not isinstance(item_id, str) or not item_id or not isinstance(text, str):
            raise _MalformedUpstream("invalid suggestion item")
        # 제어문자는 정규화·strip 전 원문에서 먼저 본다. strip 뒤에 보면 앞뒤 개행·탭이
        # 조용히 사라져 "한 줄 문구"라는 계약이 우회된다.
        if _forbidden_characters(text):
            raise _MalformedUpstream("suggestion contains control characters")
        # 입력창에 그대로 들어가는 문구다. NFC 로 접고 앞뒤 공백을 떼운 뒤에 길이·중복을
        # 판정한다 — '가' 와 '가 ' 가 서로 다른 추천으로 남지 않게 한다.
        normalized = unicodedata.normalize("NFC", text).strip()
        if not _MIN_TEXT_LENGTH <= len(normalized) <= _MAX_TEXT_LENGTH:
            raise _MalformedUpstream("suggestion length out of range")
        items.append({"id": item_id, "text": normalized})
    if len(items) != _SUGGESTION_COUNT:
        raise _MalformedUpstream("ready set must have three suggestions")
    if len({item["id"] for item in items}) != _SUGGESTION_COUNT:
        raise _MalformedUpstream("ready suggestion ids must be distinct")
    if len({item["text"] for item in items}) != _SUGGESTION_COUNT:
        raise _MalformedUpstream("ready suggestions must be distinct")
    return _Upstream(
        status=_READY,
        suggestion_set_id=set_id,
        suggestions=tuple(items),
        reason_code=reason_code,
        retry_after_ms=None,
    )


def _payload(
    turn: ChatStreamTurn,
    *,
    status: str,
    based_on_turn_no: int | None,
    upstream: _Upstream | None = None,
) -> dict:
    return {
        "turnId": turn.id,
        "runId": turn.chat_svc_run_id,
        "basedOnTurnNo": based_on_turn_no,
        "status": status,
        "suggestionSetId": upstream.suggestion_set_id if upstream else None,
        "suggestions": [dict(item) for item in upstream.suggestions] if upstream else [],
        "reasonCode": upstream.reason_code if upstream else None,
        "retryAfterMs": upstream.retry_after_ms if upstream else None,
    }


# ── 실행 ─────────────────────────────────────────────────────


async def _forward(
    chat: ChatSvcClients,
    turn: ChatStreamTurn,
    *,
    member_id: int,
    method: str,
    based_on_turn_no: int,
    budget: _Budget,
):
    rest = chat.lookup
    if method == "POST":
        return await rest.post(
            ChatSvcRest.reply_suggestions_path(turn.chat_svc_run_id),
            member_id=member_id,
            json={"basedOnTurnNo": based_on_turn_no},
            timeout=budget.remaining(),
        )
    return await rest.get(
        ChatSvcRest.reply_suggestions_path(turn.chat_svc_run_id, based_on_turn_no),
        member_id=member_id,
        timeout=budget.remaining(),
    )


async def _run(
    chat: ChatSvcClients,
    db: AsyncSession,
    *,
    member_id: int,
    character_ref: str,
    turn_id: str,
    method: str,
    enabled: bool,
    budget: _Budget,
) -> tuple[int, dict]:
    turn = await _owned_turn(
        db, member_id=member_id, character_ref=character_ref, turn_id=turn_id
    )
    if method not in ("POST", "GET"):
        raise _invalid_request()
    if not enabled:
        # flag off — 소유권만 확인하고 upstream 은 부르지 않는다.
        return 200, _payload(turn, status="disabled", based_on_turn_no=None)
    if (
        await get_stage(db, member_id=member_id, character_id=turn.character_id)
        >= GIRLFRIEND_STAGE
    ):
        # 여자친구가 된 뒤에는 추천 답변을 주지 않는다 — 이제는 미션이 아니라 그냥 대화라
        # 정답 같은 후보를 내밀지 않는다. flag off 와 같은 모양으로 숨기고, 생성 비용이
        # 드는 upstream 도 부르지 않는다. 앱 세 플랫폼 모두 disabled 를 빈 목록으로 읽는다.
        return 200, _payload(turn, status="disabled", based_on_turn_no=None)

    status_code, body = await chat_svc.generation_result(
        chat,
        member_id,
        turn.chat_svc_run_id,
        turn.client_message_id,
        timeout=budget.remaining(),
    )
    based_on_turn_no = _based_on_turn_no(turn, status_code, body)

    response = await _forward(
        chat,
        turn,
        member_id=member_id,
        method=method,
        based_on_turn_no=based_on_turn_no,
        budget=budget,
    )
    if response is None:
        raise _unavailable()
    if response.status_code == 404:
        # chat-svc 는 run 소유권 불일치를 404 로 알린다 — 우리 원장과 어긋난 결속이다.
        raise _not_found()
    if response.status_code == 409:
        # 기준 응답이 아직 확정되지 않았다는 뜻이다(우리 terminal 확인과 어긋난 경우 포함).
        raise _not_ready()
    if response.status_code not in (200, 202):
        raise _unavailable()
    try:
        payload = response.json()
    except ValueError as exc:
        raise _unavailable() from exc
    try:
        upstream = _parse_upstream(
            payload, run_id=turn.chat_svc_run_id, based_on_turn_no=based_on_turn_no
        )
    except _MalformedUpstream as exc:
        raise _unavailable() from exc
    status_code = 202 if method == "POST" and upstream.status == _GENERATING else 200
    return status_code, _payload(
        turn,
        status=upstream.status,
        based_on_turn_no=based_on_turn_no,
        upstream=upstream,
    )


async def suggestions_for_turn(
    chat: ChatSvcClients,
    db: AsyncSession,
    *,
    member_id: int,
    character_ref: str,
    turn_id: str,
    method: str,
    enabled: bool,
) -> tuple[int, dict]:
    """확정 turn 의 추천 답변을 조회(POST 는 요청)한다. (status_code, payload) 를 돌려준다.

    실패는 ReplySuggestionsRejected(detail={"code": ..., "retryable": ...}) 로만 알린다. 소유권 조회를
    포함한 전체 작업이 하나의 2초 예산 안에서 끝난다 — 초과하면 503 이다. 그 거절과
    CancelledError 는 그대로 올리고, 그 밖의 예상 밖 예외도 503 으로 접어 raw traceback 이
    공개 API 로 새지 않게 한다.
    """
    budget = _Budget(TOTAL_BUDGET_SECONDS)
    try:
        async with asyncio.timeout(TOTAL_BUDGET_SECONDS):
            return await _run(
                chat,
                db,
                member_id=member_id,
                character_ref=character_ref,
                turn_id=turn_id,
                method=method,
                enabled=enabled,
                budget=budget,
            )
    except TimeoutError as exc:
        raise _unavailable() from exc
    except (ReplySuggestionsRejected, asyncio.CancelledError):
        # 우리가 의도한 실패와 취소는 모양을 바꾸지 않는다.
        raise
    except Exception as exc:  # noqa: BLE001
        raise _unavailable() from exc
