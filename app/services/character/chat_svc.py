"""Transport and response normalization for API-owned conversation progression.

chat-svc owns generation and judgment. API durable run jobs own retry, result
application, and explicit call completion, using immutable run/chapter identity.
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from dataclasses import dataclass
from typing import Literal

from app.config import get_settings
from app.services.character import relationship
from app.services.character.chat_svc_http import ChatSvcClients, ChatSvcRest
from app.services.character.chat_svc_batch import (
    CanonicalGenerationResult,
    GenerationReference,
)
from app.services.character.run_open import (
    LocaleNotAvailable,
    NoChapterCause,
    RunOpenReason,
    RunOpenRejected,
    settlement_wait_timeout,
)
from app.services.character.voice_lookup import (
    CallVoice,
    VoiceLanguageUnavailable,
    pick_voice,
    resolve_call_voice,
    voice_languages,
)
from app.services.common.db_work_budget import db_work_session

logger = logging.getLogger(__name__)


# ─────────────────────────── 전송 계층 ───────────────────────────
#
# HTTP 조립(URL·헤더·예외)은 전부 `ChatSvcRest` 가 한다. 클라이언트는 진입점이 만들어
# `chat: ChatSvcClients` 로 넘긴다(ADR-0035 X3). 시한은 클라이언트에 실려 있어, 호출마다
# 시한이 맞는 쪽(lookup·turn·aside·recovery)을 고른다.

async def _is_usable(
    chat: ChatSvcClients,
    member_id: int, run_id: str, *, expected_identity=None, character_uid=None, observed=None
) -> bool | None:
    """Unknown contracts neither admit generation nor authorize early finalize.

    `observed` 를 주면 같은 스냅샷의 run `locale` 을 거기 적는다 — 언어 비교에 run 을
    한 번 더 읽지 않게 한다.
    """
    res = await chat.lookup.get(ChatSvcRest.run_path(run_id), member_id=member_id)
    if res is None or res.status_code >= 500:
        return None
    if res.status_code != 200:
        return False
    try:
        body = res.json()
        if observed is not None and isinstance(body, dict):
            observed["locale"] = body.get("locale")
        if expected_identity is not None:
            actual = _identity_from_run_body(
                body, member_id=member_id, character_id=expected_identity.character_id,
                character_uid=character_uid, run_id=run_id,
            )
            if actual is None or actual.stage_uid != expected_identity.stage_uid:
                return None
        chapter, turn = body["chapter"], body["turn"]
        status, limit, remaining = chapter["status"], chapter["turnLimit"], turn["remaining"]
        if status not in {"ACTIVE", "RESOLVING", "COMPLETED", "ABANDONED"}:
            return None
        if limit is None:
            if remaining is not None:
                return None
        elif type(limit) is not int or limit <= 0 or type(remaining) is not int or not 0 <= remaining <= limit:
            return None
        return status == "ACTIVE" and (remaining is None or remaining > 0)
    except (KeyError, TypeError, ValueError, AttributeError):
        return None


@dataclass(frozen=True)
class Settlement:
    """정산 결과. 통화의 성패가 여기서 정해진다."""

    #: PASS 면 그 챕터를 깬 것이다.
    passed: bool
    #: chat-svc 가 판정한 이번 챕터의 **절대 점수**. 옛 계약의 run 은 None 이다.
    #: 4축(`affinity_{axis}`)은 080 에서 은퇴했다 — 축별 값은 오지 않는다.
    affinity_score: int | None = None
    #: 이번 챕터의 목표. PASS 정산에서만 원장의 offset 에 더한다. 옛 run 은 None 이다.
    affinity_target: int | None = None
    #: 왜 그렇게 판정됐는지. 실패 사유를 화면에 쓰려면 이걸 본다.
    reason_codes: tuple[str, ...] = ()
    #: 캐릭터의 마지막 대사. **정산 전용 finalize 이후로는 항상 None 이다.**
    #: chat-svc 가 종단 대사를 더 이상 생성하지 않는다(`characterDialogue` 부재).
    #: 필드를 남겨 두는 이유는 앱 응답 계약(`final_dialogue`)이 이미 nullable 이라
    #: 지우면 계약만 흔들고 얻는 게 없기 때문이다.
    dialogue: str | None = None
    run_id: str | None = None
    stage_uid: uuid.UUID | None = None


async def finalize_run(chat: ChatSvcClients, member_id: int, run_id: str) -> Settlement | None:
    """판을 닫고 성패를 받아 온다. 실패하면 None — 호출부가 판단을 대신해야 한다."""
    body = await _finalize_raw(chat, member_id, run_id)
    if body is None:
        return None
    return normalize_settlement(body, run_id=run_id)


def _rejected_affinity(value: object) -> bool:
    """원장에 쓸 수 없는 점수인가. None 은 "그 값이 없다"라 거부하지 않는다.

    `bool` 은 `int` 의 하위형이라 `type(value) is not int` 로 따로 막는다 — True 가
    점수 1 로 원장에 들어가면 조용히 틀린 값이 쌓인다.
    """
    if value is None:
        return False
    return type(value) is not int or value < 0


def normalize_settlement(body: dict, *, run_id: str) -> Settlement | None:
    try:
        # A typed settlement is also closure proof for retiring missing stream
        # references. A verdict-shaped body from an open run is insufficient.
        chapter = body.get("chapter")
        if not isinstance(chapter, dict) or chapter.get("status") != "COMPLETED":
            return None
        settlement = body["settlement"]
        outcome = settlement["outcome"]
        stage_uid = uuid.UUID(body["chapterUid"])
        actual_run_id = body["runId"]
        affinity_score = settlement.get("affinityScore")
        affinity_target = settlement.get("affinityTarget")
        reasons = settlement.get("reasonCodes")
        dialogue = body.get("characterDialogue")
        if outcome not in ("PASS", "FAIL") or actual_run_id != run_id:
            return None
        # 잘못된 점수를 원장에 쓰느니 정산을 거부한다.
        if _rejected_affinity(affinity_score) or _rejected_affinity(affinity_target):
            return None
        if not isinstance(reasons, list) or any(
            not isinstance(value, str) for value in reasons
        ):
            return None
        if dialogue is not None and not isinstance(dialogue, str):
            return None
        return Settlement(
            passed=outcome == "PASS",
            affinity_score=affinity_score,
            affinity_target=affinity_target,
            reason_codes=tuple(reasons),
            dialogue=dialogue,
            run_id=actual_run_id,
            stage_uid=stage_uid,
        )
    except (KeyError, TypeError, ValueError, AttributeError):
        return None


async def _finalize_raw(chat: ChatSvcClients, member_id: int, run_id: str) -> dict | None:
    """턴을 다 쓴 run 을 정산한다.

    chat-svc 는 여기서 챕터 공략도를 판정해 PASSED/FAILED 로 확정한다. 이걸 안 부르면
    챕터가 RESOLVING 에 머물러 **다음 run 을 열 수도, 단계가 오를 수도 없다.**
    미션 성공이 단계로 이어지는 지점이 바로 여기다.
    """
    try:
        # 정산은 챕터 판정이라 수십 초가 걸린다 — 조회용 시한으로는 반드시 끊긴다(turn).
        res = await chat.turn.post(
            ChatSvcRest.run_path(run_id, "finalize"),
            member_id=member_id,
            json={"clientActionId": uuid.uuid5(uuid.NAMESPACE_URL, "api-svc:finalize:" + run_id).hex},
        )
        if res is None:
            return None
        if res.status_code == 200:
            body = res.json()
            logger.info(
                "chat_svc.finalized run=%s chapter=%s stage=%s",
                run_id,
                (body.get("chapter") or {}).get("status"),
                (body.get("relationship") or {}).get("stage"),
            )
            return body
        logger.warning("chat_svc.finalize status=%s run=%s", res.status_code, run_id)
    except Exception:  # noqa: BLE001
        logger.warning("chat_svc.finalize_failed run=%s", run_id, exc_info=True)
    return None


async def close_run_on_exit(chat: ChatSvcClients, member_id: int, run_id: str) -> bool:
    """사용자 나가기를 run 종류에 맞는 무정산 종료 명령으로 보낸다.

    챕터 도전은 `/abandon`으로 `ABANDONED` 처리해 재도전을 열고, 관계 완주 뒤
    FREE_CHAT은 `/end`로 `COMPLETED` 처리한다. 판별 기준은 로컬 stage나 문자열
    mode가 아니라 chat-svc 계약의 `chapter.turnLimit` 부재 여부다.

    실패해도 로컬 통화 종료 자체는 막지 않는다. 사용자는 이미 나가는 중이며,
    durable 작업은 실패를 기록하고 같은 run의 종료를 재시도한다.
    """
    rest = chat.lookup
    if not rest.configured:
        return False
    try:
        current = await rest.get(ChatSvcRest.run_path(run_id), member_id=member_id)
        if current is None or current.status_code != 200:
            logger.warning(
                "chat_svc.exit_read status=%s run=%s",
                None if current is None else current.status_code,
                run_id,
            )
            return False
        chapter = current.json().get("chapter")
        if not isinstance(chapter, dict) or "turnLimit" not in chapter:
            logger.warning("chat_svc.exit_invalid_contract run=%s", run_id)
            return False
        turn_limit = chapter["turnLimit"]
        if turn_limit is None:
            action = "end"
            payload = {"clientActionId": uuid.uuid4().hex}
        elif isinstance(turn_limit, int) and not isinstance(turn_limit, bool) and turn_limit > 0:
            action = "abandon"
            payload = {}
        else:
            logger.warning("chat_svc.exit_invalid_turn_limit run=%s", run_id)
            return False
        res = await rest.post(
            ChatSvcRest.run_path(run_id, action),
            member_id=member_id,
            json=payload,
        )
        if res is not None and res.status_code == 200:
            logger.info("chat_svc.exit_closed action=%s run=%s", action, run_id)
            return True
        logger.warning(
            "chat_svc.exit_close status=%s action=%s run=%s",
            None if res is None else res.status_code,
            action,
            run_id,
        )
    except Exception:  # noqa: BLE001
        logger.warning("chat_svc.exit_close_failed run=%s", run_id, exc_info=True)
    return False


async def active_run(chat: ChatSvcClients, member_id: int, character_uid: uuid.UUID) -> str | None:
    """이 사람의 진행 중인 판. 없으면 None."""
    rest = chat.lookup
    if not rest.configured:
        return None
    try:
        res = await rest.get(rest.journey_path(str(character_uid)), member_id=member_id)
        if res is None or res.status_code != 200:
            return None
        return next(
            (c["activeRunId"] for c in (res.json().get("chapters") or []) if c.get("activeRunId")),
            None,
        )
    except Exception:  # noqa: BLE001 — 못 찾으면 판정을 못 할 뿐이다
        logger.warning(
            "chat_svc.active_run_failed character_uid=%s", character_uid, exc_info=True
        )
        return None


async def free_chat_turn_count(chat: ChatSvcClients, member_id: int, character_uid: uuid.UUID) -> int | None:
    """이 사람이 이 캐릭터 FREE_CHAT에서 누적한 턴 — 관계도 표시값.

    누적의 정본은 chat-svc run 원장이고, journey 의 FREE_CHAT 카드가 `turnCount`
    로 실어 준다. 여기서 다시 계산하지 않는다. FREE_CHAT 카드만 이 필드를 싣는다
    (게이트 카드는 없다). 못 읽으면 None — 표시가 화면을 깨면 안 된다.
    """
    rest = chat.lookup
    if not rest.configured:
        return None
    try:
        res = await rest.get(rest.journey_path(str(character_uid)), member_id=member_id)
        if res is None or res.status_code != 200:
            return None
        return next(
            (
                c["turnCount"]
                for c in (res.json().get("chapters") or [])
                if c.get("turnCount") is not None
            ),
            None,
        )
    except Exception:  # noqa: BLE001 — 못 읽으면 표시만 비운다
        logger.warning(
            "chat_svc.turn_count_failed character_uid=%s", character_uid, exc_info=True
        )
        return None


async def content_locales(
    chat: ChatSvcClients,
    character_uid: uuid.UUID | None, *, member_id: int | None
) -> list[str] | None:
    """이 캐릭터의 대화 콘텐츠가 발행된 언어들.

    정본은 chat-svc 카탈로그의 `availableLocales` 다. chat-svc 발행 게이트가 캐릭터가
    나르는 언어 = 그 캐릭터의 모든 챕터를 그 언어로 열 수 있는 언어를 보장한다
    (`content_cli/publish.py` `locale_membership_gaps`). 못 읽으면 None — 그때는
    세션 워커가 chat-svc 의 거절을 받아 통화를 닫는다. 비로그인(`member_id` None)도 묻지 않는다.
    """
    rest = chat.lookup
    if character_uid is None or member_id is None or not rest.configured:
        return None
    try:
        res = await rest.get(rest.character_path(str(character_uid)), member_id=member_id)
        if res is None or res.status_code != 200:
            return None
        locales = res.json().get("availableLocales")
        if not isinstance(locales, list):
            return None
        return [locale for locale in locales if isinstance(locale, str)]
    except Exception:  # noqa: BLE001 — 못 읽으면 판정을 세션 워커에 맡긴다
        logger.warning(
            "chat_svc.content_locale_failed character_uid=%s", character_uid, exc_info=True
        )
        return None


async def call_languages(
    chat: ChatSvcClients,
    db, *, character_id: int, character_uid: uuid.UUID | None, member_id: int | None
) -> list[str]:
    """이 캐릭터와 통화할 수 있는 언어 = Voice 가 있고 대화 콘텐츠도 발행된 언어.

    사용자에게는 목소리가 없든 콘텐츠가 없든 "이 언어로는 통화할 수 없다" 한 가지다.
    콘텐츠 언어를 못 읽으면 Voice 언어만 본다.
    """
    voiced = await voice_languages(db, character_id=character_id)
    published = await content_locales(chat, character_uid, member_id=member_id)
    return voiced if published is None else [lang for lang in voiced if lang in published]


async def resolve_call_start_voice(
    chat: ChatSvcClients,
    db, *, member_id: int, character_id: int, character_uid: uuid.UUID | None
) -> CallVoice:
    """통화 시작의 언어 검사. 계정 언어가 `call_languages` 밖이면 `VoiceLanguageUnavailable`.

    `available` 은 통화할 수 있는 언어다 — 앱이 그중 하나로 바꿔 다시 걸게 한다.
    """
    languages = await call_languages(
        chat,
        db, character_id=character_id, character_uid=character_uid, member_id=member_id
    )
    try:
        voice = await resolve_call_voice(db, member_id=member_id, character_id=character_id)
    except VoiceLanguageUnavailable as exc:
        locale = exc.locale
    else:
        if voice.locale in languages:
            return voice
        locale = voice.locale
    raise VoiceLanguageUnavailable(character_id=character_id, locale=locale, available=languages)


# ─────────────────────── 통화 한 판 = 챕터 한 판 ───────────────────────
#
# 통화에 새로 들어오면 지난 판의 대화가 이어지면 안 된다. 남은 턴도 지난 판이
# 깎아 먹은 채로 시작한다(15턴 중 8턴 남은 상태로 시작하는 식).
#
# 기존 run의 정산과 무정산 종료는 API의 durable 작업으로 처리한다.
# 새 run을 열기 전에 그 작업이 끝났는지 확인하여 이전 run을 재사용하지 않는다.

async def ensure_run(
    chat: ChatSvcClients,
    member_id: int, ledger_character_id: int, character_uid: uuid.UUID
) -> str:
    """이 사람의 진행 중인 run. 없으면 journey 상태로 고른 챕터로 연다.

    journey 의 `activeRunId` 를 먼저 본다 — 열린 run 이 있는데 새로 만들면 409 다.
    열지 못하면 이유를 담은 `RunOpenRejected` 를 던진다.
    """
    if not chat.lookup.configured:
        raise RunOpenRejected(RunOpenReason.UPSTREAM_UNAVAILABLE)
    if not await await_finalize(member_id, ledger_character_id):
        raise RunOpenRejected(RunOpenReason.SETTLEMENT_PENDING)
    return await _open_run(
        chat,
        member_id, ledger_character_id, character_uid, prefix="chat_svc"
    )


@dataclass(frozen=True)
class _NextStage:
    """열 챕터와, 그 챕터가 이어받을 조상 run."""

    stage_uid: str
    #: 직전 챕터를 깬 run. 게이트 챕터에만 실린다 — 통화는 계보를 스스로 만든다.
    carryover_from_run_id: str | None


async def _next_chapter(member_id: int, ledger_character_id: int) -> _NextStage:
    """지금 열어야 할 챕터와 그 조상. 우리 단계와 우리 원장으로 푼다(ADR-0017).

    예전에는 chat-svc journey 의 `chapters[].status` 에서 골랐다(`pick_chapter`). 관계
    진행의 정본이 이쪽으로 오면서 저쪽 카드 상태를 보지 않는다 — 게이트 챕터는 선형이고
    단계는 깬 개수라, 단계 `n` 인 사용자가 도전할 것은 `n + 1` 번째 게이트 챕터다.

    조상(`carryoverFromRunId`)도 여기서 정한다. chat-svc 가 playthrough 를 은퇴하면 저쪽은
    "어느 run 에서 이어받나"를 스스로 계산할 수 없다.

    **통화에는 싣지 않는다.** 저쪽 `_create_free_chat` 이 그 필드를 명시적으로 거절한다
    ("free chat computes its own lineage") — 통화의 계보는 선행 챕터 PASS 뒤에 지난 통화들이
    붙는 사슬이라 호출자가 고르지 못한다. 판별자는 `mode` 가 아니라 턴 예산의 부재다.

    열 챕터가 없으면 원인을 판정해 `NO_OPENABLE_CHAPTER` 로 던진다. 카탈로그 조회 자체가
    실패하면 "열 챕터 없음"으로 뭉개지 않고 `UPSTREAM_UNAVAILABLE`(재시도 가능)로 던진다.
    """
    from app.db.session import AsyncSessionLocal

    try:
        async with db_work_session(session_factory=AsyncSessionLocal) as db:
            chapter = await resolve_next_chapter(db, member_id, ledger_character_id)
            if chapter is None:
                raise await _no_chapter_rejection(db, member_id, ledger_character_id)
            return chapter
    except RunOpenRejected:
        raise
    except Exception as exc:  # noqa: BLE001 — 카탈로그 조회 실패는 분류하지 않은 실패다
        logger.warning(
            "chat_svc.chapter_lookup_failed member=%s character=%s",
            member_id, ledger_character_id, exc_info=True,
        )
        raise RunOpenRejected(RunOpenReason.UPSTREAM_UNAVAILABLE) from exc


async def _no_chapter_rejection(
    db, member_id: int, ledger_character_id: int
) -> RunOpenRejected:
    """`resolve_next_chapter` 가 None 일 때의 거절. 원인 판정이 실패해도 열 챕터가 없다는
    사실은 이미 확인했으므로 원인만 비운다."""
    from app.services.character import stage_catalog

    cause: NoChapterCause | None = None
    try:
        stage = await relationship.get_stage(
            db, member_id=member_id, character_id=ledger_character_id
        )
        cause = await stage_catalog.explain_no_next(db, ledger_character_id, stage)
    except Exception:  # noqa: BLE001 — 원인은 보조 정보다
        logger.warning(
            "chat_svc.no_chapter_cause_failed member=%s character=%s",
            member_id, ledger_character_id, exc_info=True,
        )
    return RunOpenRejected(RunOpenReason.NO_OPENABLE_CHAPTER, cause=cause)


async def resolve_next_chapter(
    db, member_id: int, ledger_character_id: int
) -> _NextStage | None:
    """`_next_chapter` 의 알맹이. 세션을 열지 않으므로 요청 트랜잭션에서도 부를 수 있다."""
    from app.services.character import stage_catalog

    stage = await relationship.get_stage(
        db, member_id=member_id, character_id=ledger_character_id
    )
    chapter = await stage_catalog.stage_for_progress(db, ledger_character_id, stage)
    if chapter is None:
        return None
    carryover = None
    if chapter.turn_limit is not None and stage > 0:
        previous = await stage_catalog.stage_for_progress(
            db, ledger_character_id, stage - 1
        )
        if previous is not None:
            carryover = await relationship.last_passed_run_id(
                db,
                member_id=member_id,
                character_id=ledger_character_id,
                stage_uid=previous.stage_uid,
            )
    return _NextStage(str(chapter.stage_uid), carryover)


async def ensure_run_for_stream(
    chat: ChatSvcClients,
    member_id: int, ledger_character_id: int, character_uid: uuid.UUID
) -> str:
    """대화 SSE 가 쓸 run. 접히는 중이거나 정산 중인 판이 있으면 기다린 뒤 연다.

    열지 못하면 이유를 담은 `RunOpenRejected` 를 던진다.
    """
    if not chat.lookup.configured:
        raise RunOpenRejected(RunOpenReason.UPSTREAM_UNAVAILABLE)
    if not await await_finalize(member_id, ledger_character_id):
        raise RunOpenRejected(RunOpenReason.SETTLEMENT_PENDING)
    return await _open_run(
        chat,
        member_id, ledger_character_id, character_uid, prefix="chat_stream"
    )


async def resolve_call_chapter(db, call) -> _NextStage | None:
    """통화 시작 시 고정한 일반 챕터를 음성 세션에도 그대로 사용한다."""
    from app.models import CharacterStage

    pinned = await db.get(CharacterStage, call.character_stage_id) if call.character_stage_id else None
    if pinned is not None and pinned.turn_limit is None:
        return _NextStage(str(pinned.stage_uid), None)
    return await resolve_next_chapter(db, call.member_id, call.character_id)


async def ensure_run_for_call(chat: ChatSvcClients, member_id: int, ledger_character_id: int, character_uid: uuid.UUID, call_id: int) -> str:
    """Pin one session per call; HTTP requests only observe the lifespan runner.

    열지 못하면 이유를 담은 `RunOpenRejected` 를 던진다. 이유를 확인하지 못한 실패는
    `UPSTREAM_UNAVAILABLE` 이다.
    """
    from app.db.session import AsyncSessionLocal
    from app.models import CallFinalizationIntent, Character, Member, VideoChatting
    from app.models.chatting.video_chatting import VideoChattingStatus
    from app.services.conversation import finalization as f, finalization_worker as w
    from app.services.conversation.call_session import prepare_call_session_request, ended_error

    async with w._session(AsyncSessionLocal) as db:
        call = await db.get(VideoChatting, call_id)
        if call is None or (call.member_id, call.character_id) != (member_id, ledger_character_id):
            raise ValueError("CALL_IDENTITY_CONFLICT")
        intent = await db.get(CallFinalizationIntent, call_id)
        if call.status != VideoChattingStatus.ACTIVE or (intent and (intent.end_requested_at or intent.completed_at)):
            raise ended_error()
        run_id = intent.run_id if intent else None
        prepared = bool(intent and intent.session_request)
        stored_request = intent.session_request if intent else None
        admitted_by_request = False
        if run_id:
            row = await f.assert_generation_allowed(db, run_id=run_id)
            if row is None or (row.member_id, row.character_id) != (member_id, ledger_character_id):
                raise ValueError("RUN_IDENTITY_CONFLICT")
            from app.services.conversation.finalization_types import RunIdentity
            expected_identity = RunIdentity(
                row.run_id, row.member_id, row.character_id, row.stage_uid,
            )
            if get_settings().chat_bound_run_admission_enabled and intent.session_request is not None:
                # The fixed session request is the admission identity. Chat still
                # checks mutable run admission atomically when accepting a turn.
                request = intent.session_request
                character = await db.get(Character, ledger_character_id)
                if (
                    not isinstance(request, dict)
                    or type(request.get("version")) is not int
                    or request.get("version") != 1
                    or type(request.get("member_id")) is not int
                    or request.get("member_id") != member_id
                    or type(request.get("character_id")) is not int
                    or request.get("character_id") != ledger_character_id
                    or character is None
                    or str(character.character_uid) != str(character_uid)
                    or request.get("character_uid") != str(character_uid)
                    or request.get("stage_uid") != str(row.stage_uid)
                    or not intent.session_idempotency_key
                    or intent.session_requested_at is None
                ):
                    raise ValueError("RUN_IDENTITY_CONFLICT")
                admitted_by_request = True
    if admitted_by_request:
        await align_run_locale(
            chat,
            member_id, ledger_character_id, run_id,
            run_locale=_stored_session_locale(stored_request),
        )
        return run_id
    if run_id:
        observed: dict = {}
        if get_settings().chat_bound_run_admission_enabled:
            from app.services.character.chat_svc_control import read_control
            from app.services.character.chat_svc_lifecycle import LifecycleTransportError
            try:
                control = await read_control(
                    chat,
                    member_id, run_id, character_uid=character_uid,
                    chapter_uid=expected_identity.stage_uid,
                )
                usable = control.admits_generation
            except LifecycleTransportError:
                usable = False
        else:
            usable = await _is_usable(
                chat,
                member_id, run_id, expected_identity=expected_identity,
                character_uid=character_uid, observed=observed,
            )
        if usable:
            run_locale = _stored_session_locale(stored_request) or observed.get("locale")
            if isinstance(run_locale, str):
                await align_run_locale(
                    chat,
                    member_id, ledger_character_id, run_id, run_locale=run_locale
                )
            return run_id
        # Unknown contracts cannot admit generation; the pinned job performs a
        # validated finite read and settles only if exhaustion is confirmed.
        await enqueue_run(chat, member_id, ledger_character_id, run_id)
        raise RunOpenRejected(RunOpenReason.UPSTREAM_UNAVAILABLE, run_id=run_id)
    if not chat.lookup.configured:
        raise RunOpenRejected(RunOpenReason.UPSTREAM_UNAVAILABLE)
    if not prepared:
        if not await await_finalize(member_id, ledger_character_id):
            raise RunOpenRejected(RunOpenReason.SETTLEMENT_PENDING)
        async with w._session(AsyncSessionLocal) as db:
            await f.lock_pair(db, member_id, ledger_character_id)
            call = await db.get(VideoChatting, call_id)
            chapter = await resolve_call_chapter(db, call)
            if chapter is None:
                raise await _no_chapter_rejection(db, member_id, ledger_character_id)
            member = await db.get(Member, member_id)
            # 언어와 Voice 는 한 결정이다(ADR-0023). 언어 행이 없으면 여기서 409 가 올라간다
            # — 통화 시작(`POST /calls`)이 먼저 걸렀어야 하지만 그 사이 어드민이 바꿨을 수 있다.
            voice = await resolve_call_voice(
                db, member_id=member_id, character_id=ledger_character_id
            )
            body = {
                **voice.session_fields(),
                "userDisplayName": (member.nickname or "").strip() or (GUEST_DISPLAY_NAME if member.status == "guest" else None),
            }
            if chapter.carryover_from_run_id is not None:
                body["carryoverFromRunId"] = chapter.carryover_from_run_id
            await prepare_call_session_request(db, call_id=call_id, request={
                "version": 1, "member_id": member_id, "character_id": ledger_character_id,
                "character_uid": str(character_uid), "stage_uid": chapter.stage_uid,
                "body": body,
            })
            intent = await db.get(CallFinalizationIntent, call_id)
            recovery_required = intent.session_last_error_code == "LEGACY_SESSION_RECOVERY_REQUIRED"
            await db.commit()
            if recovery_required:
                raise RunOpenRejected(RunOpenReason.UPSTREAM_UNAVAILABLE)
        # The session request is durable; open it from this request rather than
        # from whichever fixed consumer reaches it next.
        await w.dispatch_inline(chat, AsyncSessionLocal, call_id=call_id)
    run_id = await w.wait_for_call_session(
        AsyncSessionLocal, member_id=member_id, character_id=ledger_character_id,
        call_id=call_id, timeout_seconds=get_settings().chat_svc_turn_timeout_seconds,
    )
    if not run_id:
        raise RunOpenRejected(RunOpenReason.UPSTREAM_UNAVAILABLE)
    return run_id


# ─────────────────────── 열린 run 의 언어 전환 ───────────────────────
#
# 계정 언어를 바꾸고 하던 판(대화방·이어하기 통화)으로 돌아오면, 같은 run(턴·호감도·진행)을
# 이어가되 다음 대사·음성부터 새 언어로 나와야 한다. run 을 닫지 않고 chat-svc 에서 그
# run 의 locale·voiceId 를 같은 챕터의 새 언어 사본으로 바꾼다(`POST /v1/runs/{id}/locale`).
# 이미 나간 대사와 첫 대사(turn 0)는 그대로 남는다.
#
# chat-svc 는 그 run 의 생성·평가가 끝나지 않았으면 바꾸지 않는다(평가 입력 지문이 콘텐츠
# 버전을 해시한다). 그때는 잠깐 기다렸다 다시 묻고, 그래도 안 되면 이번 진입은 기존 언어로
# 잇는다 — 다음 진입 때 다시 시도한다. 판정 설정이 다른 사본·그 언어 사본 없음·Voice 없음도
# 기존 언어로 잇는다. 어느 실패도 대화를 막지 않는다.

#: 전환이 생성·평가 마무리를 기다리는 최대 시간(초).
LOCALE_SWITCH_WAIT_SECONDS = 4.0
#: 기다리는 동안 다시 묻는 간격(초).
LOCALE_SWITCH_POLL_SECONDS = 0.5


def _stored_session_locale(request: object) -> str | None:
    """통화 세션 요청에 고정된 언어. 옛 요청은 locale 이 없고 그때는 기본 언어(ko)였다."""
    if not isinstance(request, dict) or not isinstance(request.get("body"), dict):
        return None
    from app.models.member.content_locale import DEFAULT_CONTENT_LOCALE

    locale = request["body"].get("locale", DEFAULT_CONTENT_LOCALE)
    return locale if isinstance(locale, str) else None


def _error_code(res) -> str | None:
    try:
        detail = res.json().get("detail") or {}
        return (detail.get("error") or {}).get("code")
    except Exception:  # noqa: BLE001 — 모양이 어긋나면 코드 없음
        return None


async def align_run_locale(
    chat: ChatSvcClients,
    member_id: int,
    ledger_character_id: int,
    run_id: str,
    *,
    run_locale: str | None = None,
) -> tuple[str, str] | None:
    """열린 run 의 언어가 계정 콘텐츠 언어와 다르면 바꾼다. 바꿨으면 (locale, voiceId).

    `run_locale` 을 모르면 run 스냅샷의 `locale` 을 한 번 읽는다. 언어가 같으면 Voice 를
    찾지 않는다 — 통화는 턴마다 이 길을 지나므로 평소 비용은 계정 언어 조회 하나다.
    어떤 실패도 올리지 않는다 — 전환은 덤이고 대화가 본업이다.
    """
    try:
        return await _align_run_locale(
            chat,
            member_id, ledger_character_id, run_id, run_locale=run_locale
        )
    except Exception:  # noqa: BLE001 — 전환 실패가 턴을 깨면 안 된다
        logger.warning("run_locale.align_failed run=%s", run_id, exc_info=True)
        return None


async def _align_run_locale(
    chat: ChatSvcClients,
    member_id: int,
    ledger_character_id: int,
    run_id: str,
    *,
    run_locale: str | None,
) -> tuple[str, str] | None:
    try:
        locale = await _content_locale_for(member_id)
    except Exception:  # noqa: BLE001 — 언어를 모르면 바꾸지 않는다
        logger.warning("run_locale.account_unknown member=%s run=%s", member_id, run_id, exc_info=True)
        return None
    if run_locale is None:
        body = await _run_body(chat, member_id, run_id)
        run_locale = body.get("locale") if isinstance(body, dict) else None
        if not isinstance(run_locale, str):
            return None
    if run_locale == locale:
        return None
    try:
        voice_id = await _voice_id_for(ledger_character_id, language=locale)
    except VoiceLanguageUnavailable:
        logger.warning(
            "run_locale.kept run=%s from=%s to=%s reason=VOICE_LANGUAGE_NOT_AVAILABLE",
            run_id, run_locale, locale,
        )
        return None
    if voice_id is None:
        # 매핑 조회의 인프라 실패다. 음성 없는 run 으로 바꾸느니 기존 언어로 잇는다.
        logger.warning("run_locale.kept run=%s from=%s to=%s reason=VOICE_LOOKUP_FAILED",
                       run_id, run_locale, locale)
        return None
    loop = asyncio.get_running_loop()
    deadline = loop.time() + LOCALE_SWITCH_WAIT_SECONDS
    while True:
        res = await chat.lookup.post(
            ChatSvcRest.run_path(run_id, "locale"),
            member_id=member_id,
            json={"locale": locale, "voiceId": voice_id},
        )
        if res is not None and res.status_code == 200:
            logger.info("run_locale.switched run=%s from=%s to=%s", run_id, run_locale, locale)
            await _record_session_locale(run_id, locale=locale, voice_id=voice_id)
            return locale, voice_id
        code = _error_code(res) if res is not None else None
        if code == "RUN_LOCALE_SWITCH_BUSY" and loop.time() < deadline:
            await asyncio.sleep(LOCALE_SWITCH_POLL_SECONDS)
            continue
        logger.warning(
            "run_locale.kept run=%s from=%s to=%s status=%s code=%s",
            run_id, run_locale, locale, None if res is None else res.status_code, code,
        )
        return None


async def _record_session_locale(run_id: str, *, locale: str, voice_id: str) -> None:
    """이 run 에 묶인 통화 세션 요청의 locale·voiceId 를 실제 run 과 맞춘다.

    chat-svc 의 열린 run 은 사용자×캐릭터당 하나라 대화방과 통화가 같은 run 을 쓸 수 있다.
    어느 쪽에서 바꿨든 통화가 턴마다 비교하는 저장값이 실제 run 과 같아야 한다. 세션 요청은
    run 이 묶인 뒤로는 신원(stage·character) 대조에만 쓰여 몸통을 고쳐도 계약이 흔들리지 않는다.
    """
    from sqlalchemy import select

    from app.db.session import AsyncSessionLocal
    from app.models import CallFinalizationIntent

    try:
        async with db_work_session(session_factory=AsyncSessionLocal) as db:
            intents = (
                await db.scalars(
                    select(CallFinalizationIntent).where(CallFinalizationIntent.run_id == run_id)
                )
            ).all()
            for intent in intents:
                request = intent.session_request
                if not isinstance(request, dict) or not isinstance(request.get("body"), dict):
                    continue
                body = {**request["body"], "locale": locale, "voiceId": voice_id}
                intent.session_request = {**request, "body": body}
            await db.commit()
    except Exception:  # noqa: BLE001 — run 은 이미 바뀌었다. 다음 진입이 다시 맞춘다(멱등)
        logger.warning("run_locale.session_request_update_failed run=%s", run_id, exc_info=True)


#: 게스트가 통화할 때 캐릭터가 부르는 이름.
GUEST_DISPLAY_NAME = "게스트"


async def _display_name_for(member_id: int) -> str | None:
    """캐릭터가 이 사람을 부를 이름(회원 닉네임).

    정본은 `member.nickname` 이다. 비어 있으면 None — chat-svc 는 그때 자기 기본 이름을
    쓴다. 가입 직후 프로필을 아직 안 받은 회원이 여기 걸린다.

    `_voice_id_for` 와 같은 이유로 세션을 새로 연다 — 이 경로는 요청 세션 밖
    (SSE·배경)에서도 불린다.
    """
    from sqlalchemy import select

    from app.db.session import AsyncSessionLocal
    from app.models.member.member import Member

    try:
        async with db_work_session(session_factory=AsyncSessionLocal) as db:
            row = (
                await db.execute(
                    select(Member.nickname, Member.status).where(Member.id == member_id)
                )
            ).one_or_none()
    except Exception:  # noqa: BLE001 — 이름 조회 실패가 통화를 깨면 안 된다
        logger.warning("display_name.lookup_failed member=%s", member_id, exc_info=True)
        return None
    if row is None:
        return None
    nickname, status = row
    name = (nickname or "").strip()
    if name:
        return name
    # 게스트는 아직 이름을 준 적이 없다. 그렇다고 chat-svc 기본 이름("차성우")으로
    # 떨어지면 남의 이름으로 불리므로, 게스트라고 밝히는 편이 낫다.
    return GUEST_DISPLAY_NAME if status == "guest" else None


async def _content_locale_for(member_id: int) -> str:
    """새 run에 고정할 계정 언어를 읽는다. 실패하면 기본 언어로 대체하지 않는다."""
    from app.db.session import AsyncSessionLocal
    from app.services.member.preferences import read_account_locale

    async with db_work_session(session_factory=AsyncSessionLocal) as db:
        account = await read_account_locale(db, member_id)
    if account is None:
        raise ValueError("member content locale is missing or invalid")
    return account.content_locale


async def _voice_id_for(ledger_character_id: int, *, language: str) -> str | None:
    """캐릭터 음성 묶음에서 그 언어의 voice-svc Voice UUID 를 고른다(ADR-0025).

    언어 행이 없거나 묶음이 없으면 `VoiceLanguageUnavailable` — 통화는 열리지 않는다(409).
    조회 자체가 죽는 인프라 실패만 삼켜 None(자막 폴백)으로 연다. 요청 세션 밖에서도
    불리므로 별도 세션을 연다.
    """
    from app.db.session import AsyncSessionLocal

    try:
        async with db_work_session(session_factory=AsyncSessionLocal) as db:
            return await pick_voice(db, character_id=ledger_character_id, language=language)
    except VoiceLanguageUnavailable:
        raise
    except Exception:  # noqa: BLE001 — 매핑 조회 실패가 통화를 깨면 안 된다
        logger.warning("voice_id.lookup_failed character=%s", ledger_character_id, exc_info=True)
        return None


async def _open_run(
    chat: ChatSvcClients,
    member_id: int,
    ledger_character_id: int,
    character_uid: uuid.UUID,
    *,
    prefix: str,
) -> str:
    """열린 run을 찾거나 API 관계 단계로 고른 챕터로 새로 연다.

    **챕터 이름을 조립하지 않는다.** 캐릭터마다 명명이 다르고(`FIRST_MEETING_CAFE` vs
    `PARK_SERA_FIRST_MEETING_CLUB`) 콘텐츠 개정 때마다 바뀐다. chat-svc 가 내려준
    UID와 API 카탈로그로 고른다.

    열지 못하면 `RunOpenRejected` 를 던진다. 이유를 확인한 경우만 그 이유를 싣고, 나머지는
    전부 `UPSTREAM_UNAVAILABLE` 이다 — 실제 장애가 정상 진행 상태로 숨지 않게 한다.
    """
    from app.services.conversation.errors import ObserverCapacityExceeded

    rest = chat.lookup
    if not rest.configured:
        logger.info("%s.skip base=%s", prefix, rest.configured)
        raise RunOpenRejected(RunOpenReason.UPSTREAM_UNAVAILABLE)

    chapter = None
    try:
        res = await rest.get(rest.journey_path(str(character_uid)), member_id=member_id)
        if res is None:
            raise RunOpenRejected(RunOpenReason.UPSTREAM_UNAVAILABLE)
        if res.status_code != 200:
            logger.info(
                "%s.journey_unusable status=%s character_uid=%s",
                prefix,
                res.status_code,
                character_uid,
            )
            raise RunOpenRejected(
                RunOpenReason.UPSTREAM_UNAVAILABLE, upstream_status=res.status_code
            )

        chapters = res.json().get("chapters") or []
        for ch in chapters:
            run_id = ch.get("activeRunId")
            if not run_id:
                continue
            # 열려 있다고 다 쓸 수 있는 게 아니다. 턴을 다 쓴 run 은 RESOLVING 으로
            # 넘어가 대사를 더 못 받는다.
            usable = await _is_usable(chat, member_id, run_id)
            if usable is None:
                # None 은 "다 썼다"가 아니라 "확인하지 못했다"다(조회 실패·5xx·계약 불일치).
                # 고정 작업이 유한 조회로 소진을 확인한 뒤에만 정산하므로, 사용자에게도
                # 정상 종료가 아니라 재시도 가능한 실패로 알린다.
                await enqueue_run(chat, member_id, ledger_character_id, run_id)
                raise RunOpenRejected(RunOpenReason.UPSTREAM_UNAVAILABLE, run_id=run_id)
            if usable:
                if not await _register_run(chat, member_id, ledger_character_id, run_id):
                    raise RunOpenRejected(
                        RunOpenReason.UPSTREAM_UNAVAILABLE, run_id=run_id
                    )
                # 하던 판은 그대로 잇되, 계정 언어가 바뀌었으면 다음 대사부터 새 언어로 낸다.
                await align_run_locale(chat, member_id, ledger_character_id, run_id)
                return run_id
            logger.info("%s.run_exhausted run=%s → 정산", prefix, run_id)
            if not await enqueue_run(chat, member_id, ledger_character_id, run_id, force=True):
                raise RunOpenRejected(RunOpenReason.UPSTREAM_UNAVAILABLE, run_id=run_id)
            if not await await_finalize(member_id, ledger_character_id):
                # 턴을 다 쓴 판의 정산을 예약했다. 이번 이야기는 끝났다.
                raise RunOpenRejected(RunOpenReason.CHAPTER_ENDED, run_id=run_id)
            break

        # 열린 run 이 없다(또는 방금 정산했다). 어느 챕터를 열지는 **우리가 정한다**
        # (ADR-0017) — 예전에는 chat-svc journey 의 카드 상태에서 골랐는데, 진행의
        # 정본이 이쪽으로 오면서 우리 단계와 우리 카탈로그 사본으로 푼다.
        try:
            next_chapter = await _next_chapter(member_id, ledger_character_id)
        except RunOpenRejected as rejected:
            if rejected.reason is RunOpenReason.NO_OPENABLE_CHAPTER:
                logger.info(
                    "%s.no_openable_chapter character_uid=%s cause=%s",
                    prefix, character_uid, rejected.cause,
                )
            raise
        if next_chapter is None:  # 방어: 대체 구현이 예전 계약(None)을 돌려줄 때
            logger.info(
                "%s.no_openable_chapter character_uid=%s", prefix, character_uid
            )
            raise RunOpenRejected(RunOpenReason.NO_OPENABLE_CHAPTER)
        chapter = next_chapter.stage_uid

        # 조상은 게이트 챕터에만 실린다(`_next_chapter` 참조) — 통화에 실으면 저쪽이 400 이다.
        # 언어는 계정 콘텐츠 언어(ADR-0023) 하나이고 Voice 는 그 언어로 고른다(ADR-0025).
        locale = await _content_locale_for(member_id)
        session_body: dict[str, object] = {
            "locale": locale,
            "voiceId": await _voice_id_for(ledger_character_id, language=locale),
            "userDisplayName": await _display_name_for(member_id),
        }
        if next_chapter.carryover_from_run_id is not None:
            session_body["carryoverFromRunId"] = next_chapter.carryover_from_run_id

        res = await rest.post(
            rest.session_path(str(character_uid), chapter),
            member_id=member_id,
            extra_headers={"Idempotency-Key": uuid.uuid4().hex},
            # voiceId·locale: 계정 콘텐츠 언어로 고른 voice-svc Voice UUID 와 그 언어(ADR-0025).
            # 매핑의 정본은 우리 DB(`character_voice_language`)고, chat-svc는 둘 다 run에
            # pin만 한다 — voiceId 는 발화 접수(voice_id)로 그대로 나르고 locale 은
            # 콘텐츠 언어가 된다. 언어 행이 없으면 여기까지 오지 않는다(409).
            # voiceId 가 None 인 것은 매핑 조회의 인프라 실패뿐이고 그 run 은 자막만 돈다.
            #
            # userDisplayName: 캐릭터가 이 사람을 부를 이름. 이것도 정본은 우리
            # DB(member.nickname)이고 chat-svc는 run에 pin만 한다. None이면 저쪽이
            # 기본 이름을 쓴다 — 지금까지 모든 사용자가 그 기본 이름으로 불렸다.
            #
            # 첫 마디(turn 0)는 보내지 않는다. 정본은 chat-svc 챕터 콘텐츠
            # (`chapterDefinition.opening`)이고 저쪽이 run 을 열 때 스스로 pin 한다.
            # 우리 쪽 옛 사본(`character_stage.opening_*`)은 057 에서 지웠다.
            json=session_body,
        )
        if res is not None and res.status_code == 409:
            error = (res.json().get("detail") or {}).get("error") or {}
            if error.get("code") == "LOCALE_NOT_AVAILABLE":
                raise LocaleNotAvailable(session_body["locale"])
        if res is None or res.status_code not in (200, 201):
            status = res.status_code if res is not None else None
            logger.warning("%s.session status=%s chapter=%s", prefix, status, chapter)
            # 404 는 릴리스에 그 챕터가 없고, 500 은 챕터 콘텐츠를 싣다 실패한 것이다(LLD-C).
            # 나머지(전송 실패, 502·503·504, 예상 밖 4xx)는 분류하지 않은 실패다.
            reason = (
                RunOpenReason.CHAPTER_UNAVAILABLE
                if status in (404, 500)
                else RunOpenReason.UPSTREAM_UNAVAILABLE
            )
            raise RunOpenRejected(reason, chapter_uid=chapter, upstream_status=status)
        body = res.json()
        run_id = body.get("runId") or (body.get("run") or {}).get("runId")
        if run_id is None:
            logger.warning("%s.session_no_run keys=%s", prefix, list(body))
            raise RunOpenRejected(
                RunOpenReason.UPSTREAM_UNAVAILABLE,
                chapter_uid=chapter, upstream_status=res.status_code,
            )
        if not await _register_run(chat, member_id, ledger_character_id, run_id):
            raise RunOpenRejected(
                RunOpenReason.UPSTREAM_UNAVAILABLE, run_id=run_id, chapter_uid=chapter
            )
        return run_id
    except (
        LocaleNotAvailable, ObserverCapacityExceeded, VoiceLanguageUnavailable, RunOpenRejected
    ):
        # 이유를 아는 거절(관찰자 자리 없음은 이전 정산 대기 `await_finalize` 에서 온다)은 그대로 올린다.
        raise
    except Exception as exc:  # noqa: BLE001
        logger.warning("%s.session_failed chapter=%s", prefix, chapter, exc_info=True)
        raise RunOpenRejected(
            RunOpenReason.UPSTREAM_UNAVAILABLE, chapter_uid=chapter
        ) from exc


async def resolve_run_identity(chat: ChatSvcClients, member_id: int, character_id: int, run_id: str):
    """Read the actual run identity from Chat."""
    from sqlalchemy import select

    from app.db.session import AsyncSessionLocal
    from app.models.character.character import Character

    async with db_work_session(session_factory=AsyncSessionLocal) as db:
        character_uid = await db.scalar(
            select(Character.character_uid).where(Character.id == character_id)
        )
    body = await _run_body(chat, member_id, run_id)
    return _identity_from_run_body(
        body, member_id=member_id, character_id=character_id,
        character_uid=character_uid, run_id=run_id,
    )


def _identity_from_run_body(body, *, member_id, character_id, character_uid, run_id):
    from app.services.conversation.finalization_types import RunIdentity

    if (
        character_uid is None
        or not isinstance(body, dict)
        or body.get("characterUid") != str(character_uid)
    ):
        return None
    if not isinstance(body, dict) or body.get("runId") != run_id:
        return None
    try:
        stage_uid = uuid.UUID(body["chapterUid"])
    except (KeyError, ValueError, TypeError):
        return None
    return RunIdentity(run_id, member_id, character_id, stage_uid)


async def _register_run(chat: ChatSvcClients, member_id: int, character_id: int, run_id: str) -> bool:
    from app.db.session import AsyncSessionLocal
    from app.services.conversation.finalization import register_run

    identity = await resolve_run_identity(chat, member_id, character_id, run_id)
    if identity is None:
        return False
    async with db_work_session(session_factory=AsyncSessionLocal) as db:
        await register_run(db, identity=identity)
        await db.commit()
    return True


async def enqueue_run(
    chat: ChatSvcClients,
    member_id: int, character_id: int | None, run_id: str, *, force=False, turn_no=None
) -> bool:
    from app.db.session import AsyncSessionLocal
    from app.models.chatting.chat_run_finalization import ChatRunFinalization
    from app.services.conversation.finalization import (
        lock_pair,
        register_run,
        request_run,
    )

    if character_id is None:
        return False
    # Normal producers registered before generation. A transient identity GET must
    # not discard the now-confirmed terminal work for a known run.
    async with db_work_session(session_factory=AsyncSessionLocal) as db:
        await lock_pair(db, member_id, character_id)
        row = await db.get(ChatRunFinalization, run_id)
        if row is not None:
            if (row.member_id, row.character_id) != (member_id, character_id):
                raise ValueError("RUN_IDENTITY_CONFLICT")
            await request_run(db, run_id=run_id, force=force, turn_no=turn_no)
            await db.commit()
            return True
    identity = await resolve_run_identity(chat, member_id, character_id, run_id)
    if identity is None:
        return False
    async with db_work_session(session_factory=AsyncSessionLocal) as db:
        await register_run(db, identity=identity)
        await request_run(db, run_id=run_id, force=force, turn_no=turn_no)
        await db.commit()
    return True


async def await_finalize(member_id: int, character_id: int) -> bool:
    """같은 회원·캐릭터의 이전 run 정산이 끝났는가.

    `CHAT_STREAM_TYPED_FAILURES_ENABLED` 가 켜져 있으면 `SETTLEMENT_WAIT_SECONDS` 만 기다린다
    (`settlement_wait_timeout`). 짧게 끝나는 정상 정산은 그대로 기다리고, 길어지면 호출자가
    바로 `SETTLEMENT_PENDING` 으로 답한다.
    """
    from app.db.session import AsyncSessionLocal
    from app.services.conversation.finalization_worker import wait_for_pair

    return await wait_for_pair(
        AsyncSessionLocal,
        member_id=member_id,
        character_id=character_id,
        timeout_seconds=settlement_wait_timeout(),
        purpose="end",
    )


async def _run_body(
    chat: ChatSvcClients,
    member_id: int, run_id: str, *, rest: ChatSvcRest | None = None
) -> dict | None:
    """run 스냅샷 한 번. 대사와 남은 턴을 같은 응답에서 읽으려고 한 곳으로 모았다.

    `rest` 는 시한이 다른 클라이언트로 읽을 때만 준다(정산 판정을 기다리는 재조회는 `chat.turn`).
    """
    res = await (rest or chat.lookup).get(ChatSvcRest.run_path(run_id), member_id=member_id)
    if res is None or res.status_code != 200:
        return None
    return res.json()


async def generation_result(
    chat: ChatSvcClients,
    member_id: int,
    run_id: str,
    client_message_id: str,
    *,
    timeout: float | None = None,
) -> tuple[int | None, dict | None]:
    """Read one finite, stored generation result without starting or waiting for work.

    timeout 은 남은 예산(deadline)을 넘기기 위한 선택 인자다. 생략하면 클라이언트 시한을 쓴다.
    """
    res = await chat.lookup.get(
        ChatSvcRest.generation_path(run_id, client_message_id),
        member_id=member_id,
        timeout=timeout,
    )
    if res is None:
        return None, None
    if res.status_code != 200:
        return res.status_code, None
    try:
        body = res.json()
    except ValueError:
        return 502, None
    return 200, body if isinstance(body, dict) else None


async def batch_generation_results(
    chat: ChatSvcClients,
    references: tuple[GenerationReference, ...],
    *,
    member_id: int,
    timeout: float | None = None,
    rest: ChatSvcRest | None = None,
) -> tuple[CanonicalGenerationResult, ...]:
    """Read exact READY generation results without point-read fallback.

    `timeout` 은 남은 예산이다. 생략하면 고른 클라이언트(`rest`, 기본 `chat.lookup`)의 시한을 쓴다.
    """
    return await (rest or chat.lookup).batch_generation_results(
        references, member_id=member_id, timeout=timeout
    )


# ─────────────────────────── run 생존 판정(이어하기) ───────────────────────────
#
# 통화 재진입은 "이 run 이 아직 살아 있는가"로 가른다. `_is_usable` 은 "발화를 더 받을 수
# 있는가"만 답하고 404 를 '못 쓴다'로 보는데, 이어하기에서는 그 둘을 구분해야 한다 —
# 턴을 다 쓴 run 은 발화는 못 받아도 정산이 남은 살아 있는 판이고, 일시 장애는 판을 접을
# 근거가 아니다.

RunLivenessState = Literal["usable", "awaiting_finalize", "terminal", "unknown"]


@dataclass(frozen=True)
class RunLiveness:
    """chat-svc run 스냅샷 한 번에서 읽은 생존 상태와 투영값."""

    state: RunLivenessState
    turns_used: int | None = None
    turns_remaining: int | None = None
    turn_limit: int | None = None
    run_status: str | None = None
    #: 원본 스냅샷. 전사(`messages`)를 읽는 쪽이 같은 응답을 재사용한다.
    body: dict | None = None


def _int_or_none(value: object) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def liveness_of(body: dict | None) -> RunLiveness:
    """순수 투영. `None`·상태 문자열 부재는 모른다, `ACTIVE` 에 턴이 남았으면 쓴다,
    턴 소진·`RESOLVING` 은 정산 대기, 그 밖의 상태 문자열(COMPLETED·ABANDONED·미지)은
    끝난 판이다. 깨진 응답을 terminal 로 읽으면 게이트 챕터를 강제 정산하게 되므로,
    모양이 어긋난 본문은 전부 unknown 이다."""
    if body is None:
        return RunLiveness("unknown")
    chapter = body.get("chapter")
    turn = body.get("turn")
    chapter = chapter if isinstance(chapter, dict) else {}
    turn = turn if isinstance(turn, dict) else {}
    status = chapter.get("status")
    remaining = _int_or_none(turn.get("remaining"))
    if not isinstance(status, str):
        state: RunLivenessState = "unknown"
    elif status == "ACTIVE" and (remaining is None or remaining > 0):
        state = "usable"
    elif status in ("ACTIVE", "RESOLVING"):
        state = "awaiting_finalize"
    else:
        state = "terminal"
    return RunLiveness(
        state,
        turns_used=_int_or_none(turn.get("used")),
        turns_remaining=remaining,
        turn_limit=_int_or_none(chapter.get("turnLimit")),
        run_status=status if isinstance(status, str) else None,
        body=body,
    )


async def run_liveness(chat: ChatSvcClients, member_id: int, run_id: str) -> RunLiveness:
    """run 을 한 번 읽는다. 구조화된 RUN_NOT_FOUND 404 만 terminal, 나머지 실패는 unknown."""
    res = await chat.lookup.get(ChatSvcRest.run_path(run_id), member_id=member_id)
    if res is None:
        return RunLiveness("unknown")
    if _run_not_found(res):
        return RunLiveness("terminal")
    if res.status_code != 200:
        return RunLiveness("unknown")
    try:
        body = res.json()
    except ValueError:
        return RunLiveness("unknown")
    return liveness_of(body if isinstance(body, dict) else None)


def _run_not_found(res) -> bool:
    """라우터·프록시의 404 는 run 유실 증거가 아니다. chat-svc 오류 envelope 만 믿는다."""
    if res is None or res.status_code != 404:
        return False
    try:
        body = res.json()
    except ValueError:
        return False
    detail = body.get("detail") if isinstance(body, dict) else None
    error = detail.get("error") if isinstance(detail, dict) else None
    return isinstance(error, dict) and error.get("code") == "RUN_NOT_FOUND"


async def run_is_gone(chat: ChatSvcClients, member_id: int, run_id: str) -> bool:
    """chat-svc 가 RUN_NOT_FOUND 404 로 확답했는가. 그 밖의 실패는 False(모른다)."""
    res = await chat.lookup.get(ChatSvcRest.run_path(run_id), member_id=member_id)
    return _run_not_found(res)
