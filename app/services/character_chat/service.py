"""채팅 턴 오케스트레이션.

대사는 chat-svc 가 만든다. 이 모듈은 그 앞뒤를 맡는다.

흐름: 캐릭터 해석 → 방 get-or-create → run 확보·등록 → chat-svc 에 턴 위임
→ user+character 턴 저장 → 사진 첨부 → 음성 회선이 없으면 mp3 합성.

invariant: 영속화는 위임이 성공한 뒤에만 한다(실패 시 502 + 무저장). 위임 실패를
다른 방법으로 만든 대사로 숨기지 않는다 — 그런 대사는 chat-svc 의 run 원장에 없어서
사용자만 대화했다고 믿게 되고 두 저장소의 여정이 벌어진다.
commit은 라우트 책임 (기존 conversations 관례).
"""

import logging
import time
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.services.common.retry_after import RETRY_AFTER_SECONDS
from app.models.character.character import Character
from app.models.chatting.chatting_history import ChattingHistory
from app.models.chatting.chatting_media import ChattingMedia
from app.models.chatting.chatting_room import ChattingRoom
from app.services.chatting_room import get_or_create_room
from app.services.character.photo_plan import PHOTO_MESSAGE_TYPE, plan_photo
from app.services.conversation.last_chatting import advance_last_chatting
from app.services.observability import events
from app.services import web_free
from app.services.credit import InsufficientCredit, chat_billing
from app.services.credit.call_billing import insufficient_credit_error
from app.services.observability.request_context import current_request_id
from app.services.character import chat_svc, relationship
from app.services.character.voice_lookup import VoiceLanguageUnavailable
from app.services.tts import synthesize_reply

logger = logging.getLogger(__name__)

#: 응답과 기록에 싣는 모델 이름. 어떤 모델이 답했는지는 chat-svc 가 안다.
DELEGATED_MODEL = "chat-svc"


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
    # 통화 화면 재생 계획. 입이 움직이는 세그먼트로 바뀐 뒤로는 서버가 계획을 세우지
    # 않아 항상 None 이다. 응답 계약에 있는 자리라 남겨 둔다.
    playback: dict | None = None
    # 이번 턴에 캐릭터가 보낸 사진. 안 보내는 턴이 기본이라 대부분 None 이다.
    photo: dict | None = None
    # 응답을 읽는 음성(mp3) URL. TTS 미설정·실패면 None 이고 클라이언트는 무음으로 재생한다.
    # 재생 길이는 싣지 않는다 — 클라이언트가 오디오를 로드하면서 정확한 값을 얻는다.
    audio_url: str | None = None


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


def _delegation_unavailable(
    *, room_id: int, character_id: int, reason: str
) -> HTTPException:
    """chat-svc 위임 실패를 성공으로 위장하지 않는다."""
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
        headers={"Retry-After": RETRY_AFTER_SECONDS},
    )


def _chat_not_available(character_id: int) -> HTTPException:
    """채팅을 열지 않은 캐릭터. 스트리밍 게이트(`chat_stream.context`)와 같은 코드를 쓴다."""
    return HTTPException(
        status_code=status.HTTP_409_CONFLICT,
        detail={"code": "CHAT_STREAM_NOT_AVAILABLE"},
    )


async def send_message(
    db: AsyncSession,
    *,
    member_id: int,
    character_ref: str,
    message: str,
    tts_client_id: str | None = None,
    observation: dict[str, Any] | None = None,
) -> SendMessageResult:
    request_received_at = datetime.now(UTC)
    # 앱이 음성 채널을 들고 있으면 mp3 는 만들 필요가 없다.
    has_voice_channel = bool(tts_client_id)
    from app.services.conversation import finalization
    await finalization.begin_write(db)
    character = await _resolve_character(db, character_ref)
    await finalization.lock_pair(db, member_id, character.id)
    # 통화 시작 경로와 같은 구현을 쓴다. 조회와 삽입 사이에 남이 먼저 넣어도
    # 유니크 위반으로 죽지 않고 재조회로 흡수된다(`services.chatting_room`).
    room = await get_or_create_room(db, member_id=member_id, character_id=character.id)
    relationship_stage = await relationship.get_stage(
        db, member_id=member_id, character_id=character.id
    )

    # 채팅은 전부 chat-svc 가 한다(ADR-0017). 못 맡길 캐릭터는 아예 열지 않는다.
    if not character.chat_enabled:
        raise _chat_not_available(character.id)

    # 저쪽이 관계 정산까지 소유하므로 대사도 같이 넘긴다 — 대사와 정산이 다른 곳에서
    # 나오면 말투와 판정이 어긋난다.
    admitted_call_id = await finalization.capture_admitted_call(db, member_id=member_id, character_id=character.id)
    # 웹은 통화 중 턴만 받고 하루 답장 상한을 본다(`services.web_free`). 앱은 그대로 지나간다.
    # 이 경로는 스트림 원장(`chat_stream_turn`)을 쓰지 않아 여기서 보낸 턴은 상한에 더해지지
    # 않는다 — 막기만 한다. 웹은 스트림 경로를 쓴다.
    try:
        await web_free.guard_web_call_turn(
            db, member_id=member_id, call_id=admitted_call_id
        )
    except web_free.WebDailyLimitError as exc:
        raise exc.http_error() from None
    # 채팅방(통화 밖) 메시지 값은 위임 전에 받는다(`services.credit.chat_billing`). 모자라면
    # 402 이고 아무것도 남지 않는다. 위임이 실패하면 아래에서 돌려준다.
    charge_key: str | None = None
    if admitted_call_id is None:
        charge_key = chat_billing.request_key(current_request_id() or uuid.uuid4().hex)
        try:
            if not await chat_billing.charge_message(db, member_id=member_id, key=charge_key):
                charge_key = None
        except InsufficientCredit as exc:
            await db.rollback()
            raise insufficient_credit_error(exc) from None
    await db.commit()
    try:
        return await _delegate_turn(
            db,
            member_id=member_id,
            character=character,
            room=room,
            admitted_call_id=admitted_call_id,
            message=message,
            tts_client_id=tts_client_id,
            observation=observation,
            has_voice_channel=has_voice_channel,
            request_received_at=request_received_at,
            relationship_stage=relationship_stage,
        )
    except BaseException:
        if charge_key is not None:
            # 답을 만들지 못했다 — 받은 메시지 값을 돌려준다. 돌려주기가 실패해도 원래 오류를 낸다.
            try:
                await db.rollback()
                await chat_billing.refund_message(db, member_id=member_id, key=charge_key)
                await db.commit()
            except Exception:  # noqa: BLE001
                logger.exception("chat message refund failed key=%s", charge_key)
        raise


async def _delegate_turn(
    db: AsyncSession,
    *,
    member_id: int,
    character: Character,
    room: ChattingRoom,
    admitted_call_id: int | None,
    message: str,
    tts_client_id: str | None,
    observation: dict[str, Any] | None,
    has_voice_channel: bool,
    request_received_at: datetime,
    relationship_stage: int,
) -> SendMessageResult:
    """run 확보 → chat-svc 위임 → 이력 저장. 실패는 그대로 올라간다(부른 쪽이 메시지 값을 돌려준다)."""
    from app.services.conversation import finalization
    try:
        if admitted_call_id is not None:
            run_id = await chat_svc.ensure_run_for_call(
                member_id, character.id, character.character_uid, admitted_call_id
            )
        else:
            run_id = await chat_svc.ensure_run(
                member_id, character.id, character.character_uid
            )
    except VoiceLanguageUnavailable as exc:
        raise exc.http_error() from None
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
    generation_started = time.perf_counter()
    segments = await chat_svc.send_turn(
        member_id,
        run_id,
        message,
        character_id=character.id,
        tts_client_id=tts_client_id,
        # 검사를 마친 관찰. chat-svc 로 넘기기만 하고 아래 이력 행에는 쓰지 않는다.
        observation=observation,
    )
    generation_ms = (time.perf_counter() - generation_started) * 1000
    if segments is None:
        raise _delegation_unavailable(
            room_id=room.id, character_id=character.id, reason="send_turn"
        )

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
    # 대사는 chat-svc 가 이미 문장 단위로 쪼갠 것이라 다시 나누지 않는다.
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

    # 사진은 부가 정보다. 고르다 실패해도 답변 자체를 죽이지 않는다.
    #
    # 감정·상황 신호는 넘기지 않는다. 그 신호를 뽑던 곳이 없어졌고, 신호가 없을 때의
    # 무드(good)가 지금까지 늘 쓰이던 값이다.
    photo = None
    try:
        photo = await plan_photo(
            db,
            character.id,
            room.id,
            member_id=member_id,
            emotion=None,
            situation_tags=(),
            user_message=message,
        )
    except Exception:  # noqa: BLE001 — 사진 선택 실패가 채팅 턴을 깨면 안 된다.
        logger.warning("chat_turn.photo_failed room_id=%s", room.id, exc_info=True)

    if photo is not None:
        photo_created_at = datetime.now(UTC)
        # 사진도 이력에 한 행으로 남는다. message_type 이 'text' 가 아니라 대화 글과 구분된다.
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
        "chat_turn.completed room_id=%s generation_ms=%.0f model=%s segments=%d",
        room.id,
        generation_ms,
        DELEGATED_MODEL,
        len(reply_segments),
    )

    # 앱이 WebRTC 음성 채널을 들고 있으면 mp3 를 만들지 않는다. 4초 넘게 걸리는데
    # 그 경우 앱이 쓰지도 않고 버린다. 음성은 부가 정보라 실패해도 답변을 죽이지 않는다(무음).
    audio_url = None
    if not has_voice_channel:
        reply_text = " ".join(s.content for s in reply_segments)
        try:
            audio_url = await synthesize_reply(reply_text)
        except Exception:  # noqa: BLE001 — 음성 합성 실패가 채팅 턴을 깨면 안 된다.
            logger.warning("chat_turn.audio_failed room_id=%s", room.id, exc_info=True)

    # 이 턴이 **어떻게 처리됐는지**를 남긴다.
    #
    # 오간 말 자체는 `chatting_history` 에 이미 있다. 여기 또 담으면 같은 글을
    # 두 벌 보관하면서 개인정보만 넓히는 꼴이다. 대신 그 표에 없는 것 —
    # 어느 경로로 답했는지, 얼마나 걸렸는지 — 를 남기고 `room_id`·`user_message_id` 로
    # 원문과 이을 수 있게 한다. `path`·`model`·`followup` 은 이제 값이 하나뿐이지만
    # 이 기록을 읽는 쪽이 있을 수 있어 자리를 남긴다.
    events.record(
        "chat.turn",
        member_id=member_id,
        character_id=character.id,
        detail={
            "room_id": room.id,
            "user_message_id": user_row.id,
            "path": "chat-svc",
            "model": DELEGATED_MODEL,
            "generation_ms": round(generation_ms, 1),
            "segments": len(segments),
            "stage": relationship_stage,
            "voice": bool(tts_client_id),
            "followup": None,
        },
    )

    return SendMessageResult(
        replies=tuple(reply_segments),
        model=DELEGATED_MODEL,
        room_id=room.id,
        user_message_id=user_row.id,
        playback=None,
        photo=photo,
        audio_url=audio_url,
    )
