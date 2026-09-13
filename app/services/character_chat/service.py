"""채팅 턴 오케스트레이션 (poc chat_turn.py 기본 경로의 async 재작성, 2026-07-15).

흐름: 캐릭터 해석 → 방 get-or-create → 최근 N턴 로드 → planner(degrade 가능)
→ drift → persona render → 프롬프트 조립 → chat LLM → user+assistant 턴 저장.
invariant: 영속화는 chat LLM 성공 이후에만 (실패 시 502 + 무저장).
commit은 라우트 책임 (기존 conversations 관례).
"""

import asyncio
import logging
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from functools import lru_cache

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.models.character.character import Character
from app.models.character.character_clip import ClipStage
from app.models.chatting.chatting_history import ChattingHistory
from app.models.chatting.chatting_media import ChattingMedia
from app.models.chatting.chatting_room import ChattingRoom
from app.models.member.member_character import MemberCharacter
from app.services.character_chat.llm.client import (
    build_chat_llm_client,
    build_planner_llm_client,
)
from app.services.character_chat.llm.types import (
    ChatCompletionRequest,
    ChatMessage,
    LLMError,
)
from app.services.character import playback
from app.services.character.playback import load_playback_context
from app.services.character.photo_plan import PHOTO_MESSAGE_TYPE, plan_photo
from app.services.character_chat.persona.drift import compute_drift
from app.services.character_chat.persona.from_character import (
    build_character_card,
    build_persona_spec,
)
from app.services.character_chat.persona.renderer import render
from app.services.character_chat.planner import DEFAULT_PLAN, TurnPlanner
from app.services.character_chat.prompt import PromptBuilder, PromptContextTurn
from app.services.character_chat.segmentation import split_reply
from app.services.conversation.last_chatting import advance_last_chatting
from app.services.observability import events
from app.services.character import chat_svc, relationship
from app.services.tts import synthesize_reply

logger = logging.getLogger(__name__)


async def _none():
    """gather 자리를 맞추는 빈 코루틴(해당 단계를 건너뛸 때)."""
    return None

# poc 기본 밴드 스텁 — relationship 기능 미이식 (스펙 §3 Out)
# 말투 밴드는 이제 관계 단계에서 나온다(ADR-0015).
#
# 예전에는 "early" 로 고정돼 있었다. 페르소나에 early·established·intimate 가 다
# 정의돼 있는데도 항상 early 로 렌더링돼서, 여자친구인 캐릭터가 방금 만난 사람처럼
# 말했다. relationship.band_for_stage 가 단계를 밴드로 옮긴다.
_ROLE_MAP = {"user": "user", "character": "assistant"}


@dataclass(frozen=True)
class ReplySegment:
    message_id: int
    content: str


@dataclass(frozen=True)
class SendMessageResult:
    replies: tuple[ReplySegment, ...]
    model: str
    room_id: int
    user_message_id: int
    # 통화 화면 재생 계획(reaction -> speaking -> followup -> idle 무드).
    # 등록된 클립이 없는 캐릭터면 None 이고 클라이언트는 재생을 스킵한다.
    playback: dict | None = None
    # 이번 턴에 캐릭터가 보낸 사진. 안 보내는 턴이 기본이라 대부분 None 이다.
    photo: dict | None = None
    # 응답을 읽는 음성(mp3) URL. TTS 미설정·실패면 None 이고 클라이언트는 무음으로 재생한다.
    # 재생 길이는 싣지 않는다 — 클라이언트가 오디오를 로드하면서 정확한 값을 얻는다.
    audio_url: str | None = None


@lru_cache
def get_chat_llm_client():
    return build_chat_llm_client(get_settings())


@lru_cache
def get_turn_planner() -> TurnPlanner:
    settings = get_settings()
    return TurnPlanner(
        client=build_planner_llm_client(settings), enabled=settings.planner_enabled
    )


async def _resolve_character(db: AsyncSession, character_ref: str) -> Character:
    identity = (
        Character.id == int(character_ref)
        if character_ref.isdigit()
        else Character.handle == character_ref
    )
    character = await db.scalar(
        select(Character).where(identity)
    )
    if character is None or not character.handle:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="캐릭터를 찾을 수 없습니다."
        )
    return character


async def _get_or_create_room(
    db: AsyncSession, *, member_id: int, character_id: int
) -> ChattingRoom:
    room = await db.scalar(
        select(ChattingRoom).where(
            ChattingRoom.member_id == member_id,
            ChattingRoom.character_id == character_id,
        )
    )
    if room is not None:
        return room
    member_character = await db.scalar(
        select(MemberCharacter).where(
            MemberCharacter.member_id == member_id,
            MemberCharacter.character_id == character_id,
        )
    )
    if member_character is None:
        member_character = MemberCharacter(member_id=member_id, character_id=character_id)
        db.add(member_character)
        await db.flush()
    room = ChattingRoom(
        member_character_id=member_character.id,
        member_id=member_id,
        character_id=character_id,
    )
    db.add(room)
    await db.flush()
    return room


async def _recent_turns(
    db: AsyncSession, room_id: int, limit: int
) -> list[PromptContextTurn]:
    rows = list(
        await db.scalars(
            select(ChattingHistory)
            .where(
                ChattingHistory.chatting_room_id == room_id,
                ChattingHistory.message_type == "text",
                ChattingHistory.content.is_not(None),
            )
            .order_by(ChattingHistory.created_at.desc(), ChattingHistory.id.desc())
            .limit(limit)
        )
    )
    rows.reverse()  # 오래된 → 최근
    return [
        PromptContextTurn(role=_ROLE_MAP[row.sender_type], content=row.content)
        for row in rows
        if row.sender_type in _ROLE_MAP
    ]


def _model_name(completion) -> str:
    """응답에 실을 모델 이름. 위임한 턴은 로컬 모델을 안 쓴다."""
    return completion.model if completion is not None else "chat-svc"


def _delegation_unavailable(
    *, room_id: int, character_id: int, reason: str
) -> HTTPException:
    """chat-svc 위임 실패를 로컬 생성 성공으로 위장하지 않는다."""
    logger.warning(
        "chat_turn.delegation_unavailable room_id=%s character=%s reason=%s",
        room_id,
        character_id,
        reason,
    )
    return HTTPException(
        status_code=status.HTTP_502_BAD_GATEWAY,
        detail={
            "code": "CHAT_DELEGATION_UNAVAILABLE",
            "message": "대화 서비스를 일시적으로 사용할 수 없습니다. 잠시 후 다시 시도해 주세요.",
            "retryable": True,
        },
        headers={"Retry-After": "1"},
    )


def _chat_not_available(character_id: int) -> HTTPException:
    """채팅을 열지 않은 캐릭터. 스트리밍 게이트와 같은 코드를 쓴다.

    `chat_stream.context` 가 이 모듈을 import 하므로 그쪽 예외를 가져다 쓰면 순환이
    된다. 코드 문자열만 맞춘다.
    """
    return HTTPException(
        status_code=status.HTTP_409_CONFLICT,
        detail={"code": "CHAT_STREAM_NOT_AVAILABLE"},
    )


class _SkipPlayback(Exception):
    """위임 턴에서 재생 계획을 건너뛰기 위한 내부 신호."""


async def send_message(
    db: AsyncSession,
    *,
    member_id: int,
    character_ref: str,
    message: str,
    chat_client,
    planner: TurnPlanner,
    stage: int = ClipStage.DEFAULT,
    tts_client_id: str | None = None,
) -> SendMessageResult:
    request_received_at = datetime.now(UTC)
    # 앱이 음성 채널을 들고 있으면 mp3 는 만들 필요가 없다.
    has_voice_channel = bool(tts_client_id)
    settings = get_settings()
    from app.services.conversation import finalization
    await finalization.begin_write(db)
    character = await _resolve_character(db, character_ref)
    await finalization.lock_pair(db, member_id, character.id)
    room = await _get_or_create_room(db, member_id=member_id, character_id=character.id)
    turns = await _recent_turns(db, room.id, settings.context_turn_limit)
    # 이 회원과 이 캐릭터의 단계. 말투 밴드를 여기서 고른다.
    relationship_stage = await relationship.get_stage(
        db, member_id=member_id, character_id=character.id
    )

    # 채팅은 전부 chat-svc 가 한다(ADR-0017). 로컬 생성으로 조용히 내려가지 않는다 —
    # 그렇게 만든 대사는 chat-svc 의 run 원장에 없어서 사용자만 대화했다고 믿게 되고,
    # 두 저장소의 여정은 그만큼 벌어진다. 못 맡길 캐릭터는 아예 열지 않는다.
    if not character.chat_enabled:
        raise _chat_not_available(character.id)
    is_delegated = True

    # 플래너는 감정·상황 태그를 뽑아 **클립 선택에만** 쓰인다. 위임 캐릭터는 입이
    # 움직이는 세그먼트로 돌아서 클립을 안 고르므로, 1~2초를 그냥 버리는 셈이다.
    #
    # 위 게이트 이후 `is_delegated` 는 항상 참이라 아래 `else` 갈래들(플래너·재생
    # 계획·로컬 생성)은 이 경로에서 도달하지 않는다. 갈래만 남기고 지우지 않은 것은
    # `chat_client`·`planner` 가 라우트 의존성으로 주입되고 있어서다 — 그 배선을 걷는
    # 것은 ADR-0017 이행 4단계와 함께 한다.
    planner_started = time.perf_counter()
    plan = (
        DEFAULT_PLAN
        if is_delegated
        else await planner.plan(user_message=message, recent_turns=turns)
    )
    planner_ms = (
        plan.elapsed_ms
        if plan.elapsed_ms is not None
        else (time.perf_counter() - planner_started) * 1000
    )

    # 캐릭터 정보의 원본은 DB(character 행)다. 관리 화면에서 캐릭터를 만들면 파일 배포
    # 없이 바로 대화가 되어야 하므로 로컬 JSON 을 읽지 않는다.
    spec = build_persona_spec(character)
    card = build_character_card(character)
    recent_character_utterances = tuple(
        turn.content for turn in turns if turn.role == "assistant"
    )[-10:]
    drift_level = compute_drift(recent_character_utterances, spec.voice_spec)
    rendered = render(
        spec=spec,
        situation_tags=plan.situation_tags,
        relationship_band=relationship.band_for_stage(relationship_stage),
        drift_level=drift_level,
        exemplar_rotation=len(turns),
        user_message=message,
        skill=None,
    )
    window = PromptBuilder().build_prompt_window(
        character_card=card,
        user_message=message,
        recent_turns=turns,
        long_term_memories=[],
        compressed_context=None,
        rendered_persona=rendered,
        world_context=None,
    )
    prompt_messages = [
        ChatMessage(role=m["role"], content=m["content"])
        for m in window.to_chat_messages(system_separator="\n")
    ]

    # 말하기 전 반응은 유저 메시지만 있으면 정해진다. 메인 LLM(8초)을 기다릴 이유가 없으니
    # 지금 띄워 두고 나중에 거둔다 — 응답을 두 번에 나눠 보내게 되면 이 값이 먼저 나간다.
    #
    # 후보는 DB 에서 미리 다 읽어 둔다. AsyncSession 은 동시 사용이 안 되므로, 이 태스크가
    # 메인 흐름과 겹치는 동안 DB 를 건드리면 안 된다(이후 이력 저장과 충돌한다).
    playback_ctx = None
    reaction_task: asyncio.Task | None = None
    try:
        if is_delegated:
            raise _SkipPlayback
        playback_ctx = await load_playback_context(
            db,
            character.id,
            emotion=plan.emotion,
            situation_tags=plan.situation_tags,
            stage=stage,
        )
        # 말하기 전 영상(reaction)은 걷어냈다.
        #
        # 입이 움직이는 세그먼트로 바뀌면서 "말하기 전에 따로 트는 클립"이라는 자리가
        # 사라졌다 — idle 이 돌다가 소리가 나면 그 자리에서 입만 열린다. 남겨 두면
        # 싼 모델을 매 턴 한 번 더 부르고(1.6초) 앱은 쓰지도 않는다.
        reaction_task = None
    except _SkipPlayback:
        pass
    except Exception:  # noqa: BLE001 — 재생 계획 실패가 채팅 턴을 깨면 안 된다.
        logger.warning("chat_turn.playback_context_failed room_id=%s", room.id, exc_info=True)

    # 대화를 chat-svc 에 위임한 캐릭터는 여기서 갈라진다.
    #
    # 저쪽이 관계 정산까지 소유하므로 대사도 같이 넘긴다 — 대사와 정산이 다른 곳에서
    # 나오면 말투와 판정이 어긋난다. 위임 실패를 로컬 응답으로 숨기면 사용자는 정상
    # 대화로 오인하고 두 저장소의 여정은 더 벌어지므로 명시적인 재시도 오류를 낸다.
    delegated: list[str] | None = None
    if is_delegated:
        from app.services.conversation import finalization
        admitted_call_id = await finalization.capture_admitted_call(db, member_id=member_id, character_id=character.id)
        await db.commit()
        if admitted_call_id is not None:
            run_id = await chat_svc.ensure_run_for_call(
                member_id, character.id, character.character_uid, admitted_call_id
            )
        else:
            run_id = await chat_svc.ensure_run(
                member_id, character.id, character.character_uid
            )
        if not run_id:
            raise _delegation_unavailable(
                room_id=room.id, character_id=character.id, reason="ensure_run"
            )
        identity = await chat_svc.resolve_run_identity(member_id, character.id, run_id)
        if identity is None:
            raise _delegation_unavailable(room_id=room.id, character_id=character.id, reason='run_identity')
        if admitted_call_id is None:
            await finalization.register_run(db, identity=identity)
        else:
            await finalization.bind_call_run(db, call_id=admitted_call_id, identity=identity)
        await db.commit()
        await finalization.assert_generation_allowed(db, run_id=run_id)
        await db.commit()
        delegated = await chat_svc.send_turn(
            member_id,
            run_id,
            message,
            character_id=character.id,
            tts_client_id=tts_client_id,
        )
        if delegated is None:
            raise _delegation_unavailable(
                room_id=room.id, character_id=character.id, reason="send_turn"
            )

    generation_started = time.perf_counter()
    completion = None
    try:
        # 위임 캐릭터는 위에서 반드시 성공하거나 503으로 끝난다. 로컬 생성은 비위임
        # 캐릭터만 사용한다.
        if delegated is None:
            completion = await chat_client.complete(
                ChatCompletionRequest(messages=prompt_messages)
            )
    except LLMError as exc:
        logger.warning(
            "chat_turn.failed room_id=%s llm_client=%s error=%s",
            room.id,
            type(chat_client).__name__,
            exc,
        )
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="캐릭터 응답 생성에 실패했습니다.",
        ) from exc
    generation_ms = (time.perf_counter() - generation_started) * 1000

    committed_at = datetime.now(UTC)
    room = await db.scalar(
        select(ChattingRoom)
        .where(ChattingRoom.id == room.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    assert room is not None
    user_row = ChattingHistory(
        chatting_room_id=room.id,
        sender_type="user",
        message_type="text",
        content=message,
        occurred_at=request_received_at,
    )
    db.add(user_row)
    await db.flush()
    reply_segments: list[ReplySegment] = []
    # 위임 대사는 chat-svc 가 이미 문장 단위로 쪼갠 것이라 다시 나누지 않는다.
    segments = delegated if delegated is not None else split_reply(completion.content)
    for segment in segments:
        segment_row = ChattingHistory(
            chatting_room_id=room.id,
            sender_type="character",
            message_type="text",
            content=segment,
            occurred_at=committed_at,
        )
        db.add(segment_row)
        await db.flush()
        reply_segments.append(ReplySegment(message_id=segment_row.id, content=segment))
    await advance_last_chatting(db, room, segment_row)

    # 사진은 부가 정보다. 고르다 실패해도 답변 자체를 죽이지 않는다(playback 과 같은 태도).
    photo = None
    try:
        photo = await plan_photo(
            db,
            character.id,
            room.id,
            member_id=member_id,
            emotion=plan.emotion,
            situation_tags=plan.situation_tags,
            user_message=message,
        )
    except Exception:  # noqa: BLE001 — 사진 선택 실패가 채팅 턴을 깨면 안 된다.
        logger.warning("chat_turn.photo_failed room_id=%s", room.id, exc_info=True)

    if photo is not None:
        photo_created_at = datetime.now(UTC)
        # 사진도 이력에 한 행으로 남는다. message_type 이 'text' 가 아니라서
        # 다음 턴의 프롬프트 컨텍스트(_recent_turns)에는 섞이지 않는다.
        photo_row = ChattingHistory(
            chatting_room_id=room.id,
            sender_type="character",
            message_type=PHOTO_MESSAGE_TYPE,
            content=photo.get("title"),
            occurred_at=photo_created_at,
        )
        db.add(photo_row)
        await db.flush()
        db.add(
            ChattingMedia(
                media_id=photo["media_id"],
                chatting_history_id=photo_row.id,
                content_order=0,
            )
        )
        await advance_last_chatting(db, room, photo_row)
        photo = {**photo, "message_id": photo_row.id}

    logger.info(
        "chat_turn.completed room_id=%s planner_ms=%.0f planner_degraded=%s "
        "emotion=%s tags=%s "
        "generation_ms=%.0f model=%s segments=%d context_turns=%d",
        room.id,
        planner_ms,
        plan.degraded,
        plan.emotion,
        ",".join(plan.situation_tags),
        generation_ms,
        _model_name(completion),
        len(reply_segments),
        len(turns),
    )
    # 말한 뒤 여운과 음성은 둘 다 응답 텍스트가 있어야 정해진다. 서로를 기다릴 이유는 없어서
    # 병렬로 돌리고, 앞서 띄워 둔 reaction 도 여기서 함께 거둔다(이미 끝나 있을 가능성이 높다).
    # 셋 다 부가 정보라 실패해도 답변을 죽이지 않는다(영상은 스킵, 음성은 무음).
    reply_text = " ".join(s.content for s in reply_segments)
    followup_coro = (
        playback.pick_followup(playback_ctx, reply_text)
        if playback_ctx is not None
        else _none()
    )
    reaction_awaitable = reaction_task if reaction_task is not None else _none()

    reaction_result, followup_result, audio_result = await asyncio.gather(
        reaction_awaitable,  # 지금은 항상 _none() 이다
        followup_coro,
        # 앱이 WebRTC 음성 채널을 들고 있으면 mp3 를 만들지 않는다. 4초 넘게 걸리는데
        # 그 경우 앱이 쓰지도 않고 버린다.
        _none() if has_voice_channel else synthesize_reply(reply_text),
        return_exceptions=True,
    )

    def _ok(value):
        return None if isinstance(value, BaseException) else value

    playback_plan = None
    if playback_ctx is not None:
        playback_plan = playback.PlaybackPlan(
            mood=playback_ctx.mood,
            reaction=_ok(reaction_result),
            speaking=playback_ctx.speaking,
            followup=_ok(followup_result),
        ).as_dict()

    audio_url = _ok(audio_result)

    # 이 턴이 **어떻게 처리됐는지**를 남긴다.
    #
    # 오간 말 자체는 `chatting_history` 에 이미 있다. 여기 또 담으면 같은 글을
    # 두 벌 보관하면서 개인정보만 넓히는 꼴이다. 대신 그 표에 없는 것 —
    # 어느 경로로 답했는지, 얼마나 걸렸는지, 어떤 영상을 골랐는지 — 를 남기고
    # `room_id`·`user_message_id` 로 원문과 이을 수 있게 한다.
    events.record(
        "chat.turn",
        member_id=member_id,
        character_id=character.id,
        detail={
            "room_id": room.id,
            "user_message_id": user_row.id,
            "path": "chat-svc" if delegated is not None else "local-llm",
            "model": _model_name(completion),
            "generation_ms": round(generation_ms, 1),
            "segments": len(segments),
            "stage": relationship_stage,
            "voice": bool(tts_client_id),
            "followup": (_ok(followup_result) or {}).get("clip_key"),
        },
    )

    return SendMessageResult(
        replies=tuple(reply_segments),
        model=_model_name(completion),
        room_id=room.id,
        user_message_id=user_row.id,
        playback=playback_plan,
        photo=photo,
        audio_url=audio_url,
    )
