from dataclasses import asdict
from datetime import datetime, timezone
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_member_id_allow_dev, get_required_member_id
from app.api.content_locale import resolve_content_locale
from app.models.member.content_locale import ContentLocale
from app.api.schemas.conversation import (
    ConversationPreferences,
    ConversationPreferencesUpdate,
    CallBilling,
    CallDetailResponse,
    CallReactionRequest,
    CallReactionResponse,
    CallResponse,
    CallSession,
    CallSessionAffinity,
    CallSessionMessage,
    CallTickResponse,
    ChatPhoto,
    EndCallRequest,
    ConversationListResponse,
    ConversationRow,
    MessageItem,
    MessageListResponse,
    ReplyItem,
    SendMessageRequest,
    SendMessageResponse,
)
from app.db.session import get_db
from app.models.character.character import Character
from app.models.chatting.chatting_room import ChattingRoom
from app.services.chatting_room import get_or_create_room
from app.services.character.availability import call_allowed
from app.services.character import media as media_service
from app.services.character.chat_svc import content_locale_published, free_chat_turn_count
from app.services.character.relationship import get_stage
from app.services.character.voice_lookup import VoiceLanguageUnavailable, resolve_call_voice
from app.services.common.cursor import decode_cursor
from app.services.credit import InsufficientCredit, get_balance
from app.services.credit import call_billing
from app.services.conversation import (
    end_call,
    list_conversations,
    list_messages,
    start_or_resume_call,
)
from app.services.conversation.service import (
    abandon_call,
    leave_call,
    photos_for_messages,
    read_call_detail,
)
from app.services.conversation.timeline import logical_time
from app.services.conversation.call_aside import AsideRejected, react
from app.services.character_chat.service import send_message
from app.api.content_access import require_character, require_character_ref
from app.services.content_access import viewer_sees_adult

router = APIRouter(prefix="/api/v1", tags=["conversations"])
MAX_BIGINT = 2**63 - 1


def _invalid_cursor() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_400_BAD_REQUEST,
        detail="cursor가 유효하지 않습니다.",
    )


def _response_logical_time(message) -> datetime:
    value = logical_time(message)
    return value if value.tzinfo is not None else value.replace(tzinfo=timezone.utc)


@router.get("/conversations", response_model=ConversationListResponse)
async def conversations(
    locale: ContentLocale | None = None,
    db: AsyncSession = Depends(get_db),
    member_id: int = Depends(get_required_member_id),
):
    rows = await list_conversations(
        db, member_id, adult=await viewer_sees_adult(db, member_id),
        locale=await resolve_content_locale(db, locale, member_id),
    )
    return ConversationListResponse(conversations=[ConversationRow(**r) for r in rows])


@router.get("/conversations/{character_id}/preferences", response_model=ConversationPreferences)
async def conversation_preferences(
    character_id: int,
    db: AsyncSession = Depends(get_db),
    member_id: int = Depends(get_required_member_id),
):
    await require_character(db, character_id=character_id, member_id=member_id)
    room = await db.scalar(select(ChattingRoom).where(
        ChattingRoom.member_id == member_id, ChattingRoom.character_id == character_id,
    ))
    if room is None:
        return ConversationPreferences(is_pinned=False, notifications_muted=False)
    return ConversationPreferences(is_pinned=room.is_pinned, notifications_muted=room.notifications_muted)


@router.patch("/conversations/{character_id}/preferences", response_model=ConversationPreferences)
async def update_conversation_preferences(
    character_id: int,
    update: ConversationPreferencesUpdate,
    db: AsyncSession = Depends(get_db),
    member_id: int = Depends(get_required_member_id),
):
    await require_character(db, character_id=character_id, member_id=member_id)
    room = await get_or_create_room(db, member_id=member_id, character_id=character_id)
    if update.is_pinned is not None:
        room.is_pinned = update.is_pinned
    if update.notifications_muted is not None:
        room.notifications_muted = update.notifications_muted
    await db.commit()
    return ConversationPreferences(is_pinned=room.is_pinned, notifications_muted=room.notifications_muted)


@router.post("/conversations/{character_id}/leave", status_code=status.HTTP_204_NO_CONTENT)
async def leave_conversation(
    character_id: int,
    db: AsyncSession = Depends(get_db),
    member_id: int = Depends(get_required_member_id),
):
    await require_character(db, character_id=character_id, member_id=member_id)
    room = await db.scalar(select(ChattingRoom).where(
        ChattingRoom.member_id == member_id, ChattingRoom.character_id == character_id,
    ))
    if room is None:
        return
    room.hidden_at = datetime.now(timezone.utc)
    room.is_pinned = False
    await db.commit()


@router.get("/conversations/{character_id}/messages", response_model=MessageListResponse)
async def messages(
    character_id: int,
    cursor: str | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 30,
    db: AsyncSession = Depends(get_db),
    member_id: int = Depends(get_required_member_id),
):
    await require_character(db, character_id=character_id, member_id=member_id)
    cursor_occurred_at = None
    cursor_id = None
    if cursor:
        cursor_payload = decode_cursor(cursor)
        try:
            raw_cursor_id = cursor_payload["id"]
            if (
                isinstance(raw_cursor_id, bool)
                or not isinstance(raw_cursor_id, int)
                or not 1 <= raw_cursor_id <= MAX_BIGINT
            ):
                raise ValueError("invalid cursor id")
            cursor_id = raw_cursor_id
            if "occurred_at" in cursor_payload:
                cursor_occurred_at = datetime.fromisoformat(
                    cursor_payload["occurred_at"]
                )
                if cursor_occurred_at.utcoffset() is None:
                    raise ValueError("timezone-naive cursor")
        except (KeyError, OverflowError, TypeError, ValueError):
            raise _invalid_cursor() from None
    rows, next_cursor = await list_messages(
        db,
        member_id=member_id,
        character_id=character_id,
        limit=limit,
        cursor_occurred_at=cursor_occurred_at,
        cursor_id=cursor_id,
    )
    photos = await photos_for_messages(db, rows, member_id=member_id)
    items = [
        MessageItem(
            id=m.id,
            role=m.sender_type,
            message_type=m.message_type,
            content=m.content,
            call_id=m.video_chatting_id,
            created_at=_response_logical_time(m),
            photo=(
                ChatPhoto(message_id=m.id, **photos[m.id]) if m.id in photos else None
            ),
        )
        for m in rows
    ]
    return MessageListResponse(messages=items, next_cursor=next_cursor)


@router.post(
    "/conversations/{character_id}/calls",
    response_model=CallResponse,
    status_code=status.HTTP_201_CREATED,
)
async def start(
    character_id: int,
    db: AsyncSession = Depends(get_db),
    member_id: int = Depends(get_required_member_id),
):
    await require_character(db, character_id=character_id, member_id=member_id)
    # 앱만 막으면 우회된다. 준비 안 된 캐릭터는 여기서도 거절한다.
    if not await call_allowed(db, character_id):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="아직 통화를 준비 중인 캐릭터입니다.",
        )
    # 회원 언어의 Voice 가 없으면 통화를 열지 않는다(ADR-0025). 첫 턴에서 터지게 두지 않고
    # 통화 행을 만들기 전에(이어하기 재진입도 포함) 거절한다. chat-svc 에 위임하는 캐릭터만
    # voice-svc 를 쓴다.
    if await db.scalar(select(Character.chat_enabled).where(Character.id == character_id)):
        try:
            voice = await resolve_call_voice(db, member_id=member_id, character_id=character_id)
        except VoiceLanguageUnavailable as exc:
            raise exc.http_error() from None
        # 그 언어의 대화 콘텐츠도 통화 행을 만들기 전에 본다. 없으면 세션 열기에서야 거절된다.
        character_uid = await db.scalar(
            select(Character.character_uid).where(Character.id == character_id)
        )
        if await content_locale_published(
            character_uid, voice.locale, member_id=member_id
        ) is False:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail={"code": "LOCALE_NOT_AVAILABLE", "locale": voice.locale},
            )
    started = await start_or_resume_call(
        db, member_id=member_id, character_id=character_id
    )
    call = started.call
    # 크레딧(2026-10-21). 새 통화의 스테이지 도전 값과 여자친구 통화의 첫 1분을 통화 행과 한
    # 트랜잭션에서 받는다 — 모자라면 롤백해 새 통화 행도 남기지 않는다. 이어하기는 도전 값을 다시
    # 받지 않고, 여자친구 통화면 이용권만 확인한다.
    try:
        # 답을 한 번도 받지 못하고 끝난 지난 도전의 값을 먼저 돌려준다 — 네트워크 오류로 끊긴 판을
        # 다시 거는 사람이 두 번 내지 않게.
        await call_billing.refund_unplayed_calls(db, member_id=member_id)
        if started.created:
            await call_billing.charge_call_start(db, call=call, member_id=member_id)
        billing = await call_billing.ensure_minute_paid(
            db, call_id=call.id, member_id=member_id
        )
    except InsufficientCredit as exc:
        await db.rollback()
        raise call_billing.insufficient_credit_error(exc) from exc
    await db.commit()
    character_uid = await db.scalar(
        select(Character.character_uid).where(Character.id == character_id)
    )
    turn_count = (
        await free_chat_turn_count(member_id, character_uid)
        if character_uid is not None
        else None
    )
    return CallResponse(
        call_id=call.id,
        status=call.status,
        started_at=call.started_at,
        mission_stage=call.mission_stage,
        turn_count=turn_count,
        resumed=started.resumed,
        billing=_billing(billing),
    )


def _billing(billing: call_billing.CallBilling | None) -> CallBilling | None:
    if billing is None:
        return None
    return CallBilling(
        per_minute=billing.per_minute,
        billed_until=billing.billed_until,
        billed_minutes=billing.billed_minutes,
    )


@router.post("/calls/{call_id}/tick", response_model=CallTickResponse)
async def tick(
    call_id: int,
    db: AsyncSession = Depends(get_db),
    member_id: int = Depends(get_required_member_id),
):
    """여자친구 통화의 이용권 확인. 산 시간 안이면 그대로, 지났으면 다음 1분을 산다.

    앱은 `billed_until` 5초 전에 부르고, 응답의 `billed_until` 로 다음을 예약한다. 여자친구 통화가
    아니거나 가격이 0 이면 `per_minute` 0·`billed_until` null 이다. 거절: 402 `INSUFFICIENT_CREDIT`
    (입력·응답을 막고 충전 유도), 404 `CALL_NOT_FOUND`, 409 `CALL_NOT_ACTIVE`.
    """
    try:
        billing = await call_billing.ensure_minute_paid(
            db, call_id=call_id, member_id=member_id
        )
    except InsufficientCredit as exc:
        await db.rollback()
        raise call_billing.insufficient_credit_error(exc) from exc
    except call_billing.CallBillingError as exc:
        await db.rollback()
        raise exc.http_error() from None
    balance, _paid, _free = await get_balance(db, member_id)
    await db.commit()
    if billing is None:
        billing = call_billing.CallBilling(per_minute=0, billed_until=None, billed_minutes=0)
    return CallTickResponse(
        billed_until=billing.billed_until,
        billed_minutes=billing.billed_minutes,
        per_minute=billing.per_minute,
        credit_balance=balance,
    )


@router.post("/calls/{call_id}/abandon", status_code=status.HTTP_204_NO_CONTENT)
async def abandon(
    call_id: int,
    db: AsyncSession = Depends(get_db),
    member_id: int = Depends(get_required_member_id),
):
    """통화 중 뒤로가기. run 종류에 맞게 판정 없이 닫는다.

    챕터 도전은 `ABANDONED`, 관계 완주 뒤 FREE_CHAT은 `COMPLETED`가 된다.
    둘 다 성패 정산은 하지 않으며, 닫지 않으면 다음 진입이 열린 run을 이어받는다.
    """
    await abandon_call(db, member_id=member_id, call_id=call_id)
    await db.commit()


@router.post("/calls/{call_id}/leave", status_code=status.HTTP_204_NO_CONTENT)
async def leave(
    call_id: int,
    db: AsyncSession = Depends(get_db),
    member_id: int = Depends(get_required_member_id),
):
    """통화 화면 이탈. 판을 닫지 않는다 — 다음 진입은 같은 통화·같은 run 이다(이어하기).

    포기는 `/abandon`, 정산은 `/end`. 이 호출은 타임라인 마커만 남기고 멱등이다.
    """
    await leave_call(db, member_id=member_id, call_id=call_id)
    await db.commit()


@router.post("/calls/{call_id}/end", response_model=CallResponse)
async def end(
    call_id: int,
    body: EndCallRequest | None = None,
    db: AsyncSession = Depends(get_db),
    member_id: int = Depends(get_required_member_id),
):
    ended = await end_call(
        db,
        member_id=member_id,
        call_id=call_id,
        mission_cleared=body.mission_cleared if body else None,
    )
    fields = await _call_outcome_fields(db, member_id=member_id, call=ended.call)
    await db.commit()
    return CallResponse(
        **fields,
        final_dialogue=ended.final_dialogue,
        reason_codes=list(ended.reason_codes),
    )


async def _call_outcome_fields(db: AsyncSession, *, member_id: int, call) -> dict:
    """종료·조회 응답이 공유하는 통화 필드. 정산 결과 필드는 호출부가 얹는다."""
    stage = await get_stage(db, member_id=member_id, character_id=call.character_id)
    # 판정이 났으면 그 결과를 보여 줄 영상을 함께 준다. 아직 안 만든 단계면 null 이고
    # 앱은 결말 영상 없이 넘어간다 — 영상이 없다고 판정이 막히면 안 된다.
    result_video_url = None
    if call.mission_cleared is not None and call.mission_stage:
        result_video_url = await media_service.stage_result_video_url(
            db, call.character_id, stage=call.mission_stage, cleared=call.mission_cleared
        )
    character_uid = await db.scalar(
        select(Character.character_uid).where(Character.id == call.character_id)
    )
    turn_count = (
        await free_chat_turn_count(member_id, character_uid)
        if character_uid is not None
        else None
    )
    return dict(
        call_id=call.id,
        status=call.status,
        started_at=call.started_at,
        ended_at=call.ended_at,
        mission_stage=call.mission_stage,
        mission_cleared=call.mission_cleared,
        stage=stage,
        result_video_url=result_video_url,
        turn_count=turn_count,
    )


@router.get("/calls/{call_id}", response_model=CallDetailResponse)
async def call_detail(
    call_id: int,
    db: AsyncSession = Depends(get_db),
    member_id: int = Depends(get_required_member_id),
):
    """통화 하나와 그에 묶인 run 세션(전사·남은 턴). 이어하기 재진입 화면과 지난 통화
    열람이 이 경로다. 소유자가 아니면 404."""
    detail = await read_call_detail(db, member_id=member_id, call_id=call_id)
    fields = await _call_outcome_fields(db, member_id=member_id, call=detail.call)
    await db.commit()
    session = None
    if detail.session is not None:
        session = CallSession(
            run_status=detail.session.run_status,
            turns_used=detail.session.turns_used,
            turns_remaining=detail.session.turns_remaining,
            turn_limit=detail.session.turn_limit,
            messages=[
                CallSessionMessage(turn_no=turn_no, role=role, text=text)
                for turn_no, role, text in detail.session.messages
            ],
            affinity=(
                CallSessionAffinity(**asdict(detail.session.affinity))
                if detail.session.affinity is not None
                else None
            ),
        )
    return CallDetailResponse(
        **fields,
        final_dialogue=detail.final_dialogue,
        reason_codes=list(detail.reason_codes),
        session=session,
    )


@router.post(
    "/conversations/{character_ref}/messages",
    response_model=SendMessageResponse,
    status_code=status.HTTP_201_CREATED,
)
async def send_conversation_message(
    character_ref: str,
    request: SendMessageRequest,
    db: AsyncSession = Depends(get_db),
    member_id: int = Depends(get_member_id_allow_dev),
):
    await require_character_ref(
        db, character_ref=character_ref, member_id=member_id
    )
    # `request.stage` 는 받기만 한다. 서버가 재생 계획을 세우던 때의 입력이고, 계약에
    # 있는 필드라 남겨 두었다.
    result = await send_message(
        db,
        member_id=member_id,
        character_ref=character_ref,
        message=request.message,
        tts_client_id=request.tts_client_id,
        observation=request.observation,
    )
    await db.commit()
    return SendMessageResponse(
        replies=[
            ReplyItem(message_id=segment.message_id, reply=segment.content)
            for segment in result.replies
        ],
        room_id=result.room_id,
        model=result.model,
        playback=result.playback,
        audio_url=result.audio_url,
        # 서비스가 돌려주는 dict 에는 선택에만 쓰는 키(media_id·scenario 등)도 들어 있어서
        # 계약에 나갈 필드만 골라 담는다.
        photo=(
            ChatPhoto(
                message_id=result.photo["message_id"],
                photo_id=result.photo["photo_id"],
                url=result.photo["url"],
                preview_url=result.photo["preview_url"],
                title=result.photo["title"],
                locked=result.photo["locked"],
                unlock_cost=result.photo["unlock_cost"],
            )
            if result.photo
            else None
        ),
    )

@router.post("/calls/{call_id}/reaction", response_model=CallReactionResponse)
async def call_reaction(
    call_id: int,
    body: CallReactionRequest,
    db: AsyncSession = Depends(get_db),
    member_id: int = Depends(get_required_member_id),
):
    """사용자 행동을 보고 캐릭터가 먼저 건네는 한마디. 턴을 쓰지 않는다.

    거절 코드: 404 REACTION_DISABLED·CALL_NOT_FOUND, 409 CALL_NOT_ACTIVE·REACTION_NOT_NOW
    (진행 중 턴), 422 NO_REACTABLE_ACTION, 429 REACTION_TOO_SOON·REACTION_LIMIT_REACHED,
    502 CHAT_STREAM_UNAVAILABLE. 앱은 거절을 사용자에게 보여 주지 않고 조용히 넘긴다.
    """
    # 여자친구 통화면 한마디 전에도 이용권을 본다(턴과 같다). 모자라면 402.
    try:
        await call_billing.ensure_minute_paid(db, call_id=call_id, member_id=member_id)
    except InsufficientCredit as exc:
        await db.rollback()
        raise call_billing.insufficient_credit_error(exc) from exc
    except call_billing.CallBillingError:
        # 통화가 없거나 끝났다 — 거절 코드는 아래 `react` 가 원래대로 낸다.
        await db.rollback()
    else:
        await db.commit()
    try:
        result = await react(
            db,
            member_id=member_id,
            call_id=call_id,
            observation=body.observation,
            tts_client_id=body.tts_client_id,
        )
    except AsideRejected as exc:
        raise HTTPException(status_code=exc.status_code, detail={"code": exc.code}) from None
    return CallReactionResponse(
        dialogue=result.dialogue,
        key=result.key,
        aside_token=result.token,
        remaining=result.remaining,
    )
