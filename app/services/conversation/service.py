import logging
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timezone

from fastapi import HTTPException, status
from sqlalchemy import func, select, tuple_
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import selectinload

from app.config import get_settings
from app.models.character.character import Character
from app.models.character.character_photo import CharacterPhoto, PhotoAccessTier
from app.models.chatting.chatting_history import ChattingHistory
from app.models.chatting.chatting_media import ChattingMedia
from app.models.chatting.chatting_room import ChattingRoom
from app.models.chatting.video_chatting import VideoChatting
from app.models.media.file_store import FileStore
from app.models.member.member_character import MemberCharacter
from app.services.character import clip_picker, relationship
from app.services.character.photo import ORIGINAL, unlocked_photo_ids
from app.services.character.photo_plan import PHOTO_MESSAGE_TYPE
from app.services.character.profile_photo import profile_photo_urls
from app.services.chat_stream.retrieval import (
    GenerationCache,
    HistoryMessage,
    hydrate_history,
    hydrate_history_page,
    reconcile_turns,
)
from app.services.common.cursor import encode_cursor
from app.services.common import command_stages
from app.services.conversation import finalization, finalization_worker
from app.services.conversation.timeline import logical_time, logical_time_sql
from app.services.member import guest_limits
from app.services.observability import events
from app.services.observability.request_context import current_request_id
from app.services.storage import s3 as storage

logger = logging.getLogger(__name__)


def _utc_logical_time(history: ChattingHistory) -> datetime:
    value = logical_time(history)
    return value if value.tzinfo is not None else value.replace(tzinfo=timezone.utc)


async def _room_for(db: AsyncSession, member_id: int, character_id: int) -> ChattingRoom | None:
    return await db.scalar(
        select(ChattingRoom).where(
            ChattingRoom.member_id == member_id,
            ChattingRoom.character_id == character_id,
        )
    )


async def _lock_call_pair(db: AsyncSession, member_id: int, character_id: int) -> None:
    await finalization.lock_pair(db, member_id, character_id)


async def _ensure_room(db: AsyncSession, member_id: int, character_id: int) -> ChattingRoom:
    """프로필에서 바로 통화해도 관계 행과 대화방을 먼저 준비한다."""
    room = await _room_for(db, member_id, character_id)
    if room is not None:
        return room
    pair = await db.scalar(
        select(MemberCharacter).where(
            MemberCharacter.member_id == member_id,
            MemberCharacter.character_id == character_id,
        )
    )
    if pair is None:
        # 이 쌍을 만드는 곳이 여기만이 아니다 — `character_chat.service` 도 만들고,
        # 그쪽은 위 자문 잠금을 잡지 않는다. 통화에 들어갈 때 두 경로가 같이 도는
        # 바람에, 조회와 삽입 사이에 남이 먼저 넣어 `uq_member_character_pair` 로
        # 통화 시작이 500 이 됐다. 그러면 앱은 callID 를 못 받고, 그걸 보는
        # 고백 버튼이 통화 내내 비활성으로 남는다.
        #
        # 세이브포인트 안에서 넣고, 부딪히면 남이 넣은 행을 읽는다. 어느 쪽이
        # 이기든 결과는 같아야 하는 자리다.
        try:
            async with db.begin_nested():
                pair = MemberCharacter(member_id=member_id, character_id=character_id)
                db.add(pair)
                await db.flush()
        except IntegrityError:
            pair = await db.scalar(
                select(MemberCharacter).where(
                    MemberCharacter.member_id == member_id,
                    MemberCharacter.character_id == character_id,
                )
            )
            if pair is None:
                raise
    room = ChattingRoom(
        member_character_id=pair.id,
        member_id=member_id,
        character_id=character_id,
    )
    db.add(room)
    await db.flush()
    return room


async def list_conversations(db: AsyncSession, member_id: int) -> list[dict]:
    session_factory = async_sessionmaker(db.bind, expire_on_commit=False)
    retrieval_cache: GenerationCache = {}
    # Authentication may have opened a read transaction on the request session.
    # Close it before the finite Chat lookup; retrieval uses its own short DB units.
    await db.commit()
    if not get_settings().chat_event_driven_recovery_enabled:
        await reconcile_turns(
            session_factory, member_id=member_id, strict=False, cache=retrieval_cache
        )
    rooms = list(
        await db.scalars(
            select(ChattingRoom)
            .options(selectinload(ChattingRoom.character))
            .where(ChattingRoom.member_id == member_id)
        )
    )
    # 목록 아바타에 쓸 프로필 사진. 방마다 따로 조회하면 N+1 이라 한 번에 모은다.
    photos = await profile_photo_urls(db, [room.character_id for room in rooms])
    # 목록에서 관계 뱃지를 그리려면 필요하다. 방마다 조회하면 N+1 이라 한 번에 모은다.
    stages = await relationship.get_stages(
        db, member_id=member_id, character_ids=[room.character_id for room in rooms]
    )

    out = []
    latest_rows: list[ChattingHistory] = []
    for room in rooms:
        order_time = logical_time_sql()
        last = await db.scalar(
            select(ChattingHistory)
            .where(ChattingHistory.chatting_room_id == room.id)
            .order_by(order_time.desc(), ChattingHistory.id.desc())
            .limit(1)
        )
        pending_call = await db.scalar(
            select(VideoChatting.id).where(
                VideoChatting.member_id == member_id,
                VideoChatting.character_id == room.character_id,
                VideoChatting.status == "requested",
            )
        )
        out.append(
            {
                "character_id": room.character_id,
                "character_name": room.character.name if room.character else None,
                "handle": room.character.handle if room.character else None,
                "preview": None,
                "last_message_at": _utc_logical_time(last) if last else None,
                "urgent": pending_call is not None,
                "profile_photo_url": photos.get(room.character_id),
                "stage": stages.get(room.character_id, 0),
            }
        )
        if last is not None:
            latest_rows.append(last)
    await db.commit()
    if latest_rows:
        if get_settings().chat_event_driven_recovery_enabled:
            hydrated = await hydrate_history_page(session_factory, latest_rows, member_id=member_id)
        else:
            hydrated = await hydrate_history(
                session_factory, latest_rows, member_id=member_id, cache=retrieval_cache,
            )
        previews = {row.id: row.content for row in hydrated}
        for conversation, latest in zip(
            (item for item in out if item["last_message_at"] is not None), latest_rows
        ):
            conversation["preview"] = previews[latest.id]
    out.sort(key=lambda c: (c["last_message_at"] is not None, c["last_message_at"] or datetime.min.replace(tzinfo=timezone.utc)), reverse=True)
    return out


async def list_messages(
    db: AsyncSession,
    *,
    member_id: int,
    character_id: int,
    limit: int = 30,
    cursor_occurred_at: datetime | None = None,
    cursor_id: int | None = None,
) -> tuple[list[HistoryMessage], str | None]:
    session_factory = async_sessionmaker(db.bind, expire_on_commit=False)
    retrieval_cache: GenerationCache = {}
    await db.commit()
    if not get_settings().chat_event_driven_recovery_enabled:
        await reconcile_turns(
            session_factory,
            member_id=member_id,
            character_id=character_id,
            strict=False,
            cache=retrieval_cache,
        )
    room = await _room_for(db, member_id, character_id)
    if cursor_id is not None:
        if room is None:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="cursor가 유효하지 않습니다.",
            )
        cursor_row = await db.scalar(
            select(ChattingHistory).where(
                ChattingHistory.id == cursor_id,
                ChattingHistory.chatting_room_id == room.id,
            )
        )
        if cursor_row is None:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="cursor가 유효하지 않습니다.",
            )
        actual_cursor_time = _utc_logical_time(cursor_row)
        if cursor_occurred_at is None:
            cursor_occurred_at = actual_cursor_time
        elif cursor_occurred_at != actual_cursor_time:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="cursor가 유효하지 않습니다.",
            )
    if room is None:
        return [], None

    order_time = logical_time_sql()
    stmt = select(ChattingHistory).where(ChattingHistory.chatting_room_id == room.id)
    if cursor_occurred_at is not None and cursor_id is not None:
        stmt = stmt.where(
            tuple_(order_time, ChattingHistory.id)
            < tuple_(cursor_occurred_at, cursor_id)
        )
    stmt = stmt.order_by(order_time.desc(), ChattingHistory.id.desc()).limit(limit + 1)
    rows = list(await db.scalars(stmt))
    next_cursor = None
    if len(rows) > limit:
        rows = rows[:limit]
        last_row = rows[-1]
        next_cursor = encode_cursor(
            {
                "occurred_at": _utc_logical_time(last_row).isoformat(),
                "id": last_row.id,
            }
        )
    rows.reverse()  # 표시용 오름차순(오래된→최근)
    await db.commit()
    if get_settings().chat_history_batch_enabled or get_settings().chat_event_driven_recovery_enabled:
        hydrated = await hydrate_history_page(
            session_factory,
            rows,
            member_id=member_id,
        )
    else:
        hydrated = await hydrate_history(
            session_factory,
            rows,
            member_id=member_id,
            cache=retrieval_cache,
        )
    return hydrated, next_cursor


async def photos_for_messages(
    db: AsyncSession,
    rows: Sequence[ChattingHistory | HistoryMessage],
    *,
    member_id: int | None,
) -> dict[int, dict]:
    """이력에 섞인 사진 행 → 표시에 필요한 정보. 사진이 없으면 빈 dict.

    잠금 판정을 여기서 다시 한다. 보낼 당시 잠겨 있었어도 그 뒤에 해금했으면
    locked 가 풀린 상태로 나간다.

    URL 은 잠금과 무관하게 항상 내려보낸다 — 가림 처리는 클라이언트 몫이다(제품 결정).
    """
    photo_row_ids = [r.id for r in rows if r.message_type == PHOTO_MESSAGE_TYPE]
    if not photo_row_ids:
        return {}

    result = await db.execute(
        select(ChattingMedia.chatting_history_id, CharacterPhoto, FileStore)
        .join(CharacterPhoto, CharacterPhoto.media_id == ChattingMedia.media_id)
        .join(FileStore, FileStore.media_id == ChattingMedia.media_id)
        .where(
            ChattingMedia.chatting_history_id.in_(photo_row_ids),
            FileStore.variant_type == ORIGINAL,
        )
    )
    pairs = list(result.all())
    unlocked = await unlocked_photo_ids(db, member_id)

    out: dict[int, dict] = {}
    for history_id, photo, fs in pairs:
        locked = photo.access_tier == PhotoAccessTier.PAID and photo.id not in unlocked
        out[history_id] = {
            "photo_id": photo.id,
            "title": photo.title,
            "locked": locked,
            "unlock_cost": photo.unlock_cost,
            "url": storage.public_url(fs.key),
        }
    return out


async def start_call(
    db: AsyncSession, *, member_id: int, character_id: int
) -> VideoChatting:
    await finalization.begin_write(db)
    # 게스트는 체험 분량이 정해져 있다. **여는 자리에서 막는다** — 통화를 만들고 나서
    # 막으면 빈 판이 남고, 그 판이 active 로 걸려 다음 통화까지 못 걸게 된다.
    if await guest_limits.is_guest(db, member_id):
        used = await guest_limits.calls_used(db, member_id)
        if used >= guest_limits.GUEST_CALL_LIMIT:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail={
                    "code": "GUEST_CALL_LIMIT_REACHED",
                    "limit": guest_limits.GUEST_CALL_LIMIT,
                    "used": used,
                },
            )

    # React 개발 모드나 네트워크 재시도가 같은 요청을 동시에 보낼 수 있다. 조회부터
    # 생성까지 한 쌍씩 직렬화해야 둘 다 "active 없음"을 보고 두 행을 만들지 않는다.
    await _lock_call_pair(db, member_id, character_id)
    room = await _ensure_room(db, member_id, character_id)
    existing = await db.scalar(
        select(VideoChatting).where(
            VideoChatting.member_id == member_id,
            VideoChatting.character_id == character_id,
            VideoChatting.status == "active",
        )
    )
    intent = (
        await finalization.check_lifecycle_conflict(db, existing.id)
        if existing
        else None
    )
    from app.models.chatting.chat_run_finalization import ChatRunFinalization

    cleanup_pending = await db.scalar(
        select(ChatRunFinalization.run_id)
        .where(
            ChatRunFinalization.member_id == member_id,
            ChatRunFinalization.character_id == character_id,
            ChatRunFinalization.close_without_settlement.is_(True),
            ChatRunFinalization.state.in_(["pending", "running"]),
        )
        .limit(1)
    )
    session_cleanup_pending = await finalization.pending_session_cleanup_call_id(
        db, member_id=member_id, character_id=character_id
    )
    if cleanup_pending or session_cleanup_pending:
        await db.commit()
        ready = await finalization_worker.wait_for_pair(
            async_sessionmaker(db.bind, expire_on_commit=False),
            member_id=member_id,
            character_id=character_id,
            timeout_seconds=get_settings().chat_svc_turn_timeout_seconds,
            purpose="session",
        )
        if not ready:
            raise _settlement_unavailable()
        return await start_call(db, member_id=member_id, character_id=character_id)
    if existing is not None:
        # 통화 화면에 다시 들어온 것은 **새 판**이다. 예전에는 열려 있던 판을 그대로
        # 돌려줬는데, 그러면 지난 판의 대화와 남은 턴을 그대로 물려받았다. 통화를
        # 제대로 끝내지 않고 나가면 그 행이 영영 active 로 남아서, 그 뒤로는 아무리
        # 다시 들어와도 첫 판이 계속 이어졌다.
        #
        # 다만 화면 하나 여는 동안 요청이 두 번 올 수 있다(재시도·중복 호출).
        # 그건 같은 판으로 봐야 하므로 그대로 돌려준다.
        #
        # 가르는 기준은 **아직 한 마디도 안 했는가**다. 예전에는 "연 지 30초 안"으로
        # 봤는데, 스테이지는 다시 들어가는 것이 곧 새 도전이라 30초 안에 나갔다
        # 들어오면 지난 대화가 그대로 이어졌다 — 캐릭터가 "아까도 인사하셨는데"라고
        # 했다. 새 판은 고정된 이전 run의 정산 또는 종료가 확인된 뒤 열린다.
        #
        # 빈 판이면 재시도이고, 한 마디라도 오갔으면 사람이 다시 들어온 것이다.
        # 느린 망에서 초를 재는 것보다 이쪽이 흔들리지 않는다.
        started = existing.started_at
        if started.tzinfo is None:
            started = started.replace(tzinfo=timezone.utc)
        spoken = await db.scalar(
            select(func.count())
            .select_from(ChattingHistory)
            .where(
                ChattingHistory.chatting_room_id == room.id,
                ChattingHistory.sender_type == "user",
                ChattingHistory.created_at >= started,
            )
        )
        if not spoken:
            return existing
        if intent is not None and intent.run_id is not None:
            old_run = await db.get(ChatRunFinalization, intent.run_id)
            from app.models.character.character_stage import CharacterStage

            chapter = await db.scalar(
                select(CharacterStage).where(
                    CharacterStage.character_id == character_id,
                    CharacterStage.stage_uid == old_run.stage_uid,
                )
            )
            if chapter is not None and chapter.turn_limit is None:
                intent.end_reason = "ABANDONED_REENTRY"
                existing.status = "ended"
                existing.ended_at = datetime.now(timezone.utc)
                await finalization.request_exact_run_cleanup(db, run_id=old_run.run_id)
                await db.commit()
                return await start_call(
                    db, member_id=member_id, character_id=character_id
                )
            if old_run.state != "succeeded" and not (
                old_run.state == "idle" and old_run.close_without_settlement
            ):
                await finalization.request_run(db, run_id=old_run.run_id, force=True)
                await db.commit()
                ready = await finalization_worker.wait_for_pair(
                    async_sessionmaker(db.bind, expire_on_commit=False),
                    member_id=member_id,
                    character_id=character_id,
                    timeout_seconds=get_settings().chat_svc_turn_timeout_seconds,
                    purpose="session",
                )
                if not ready:
                    raise _settlement_unavailable()
                return await start_call(
                    db, member_id=member_id, character_id=character_id
                )
        existing.status = "ended"
        existing.ended_at = datetime.now(timezone.utc)
        await db.flush()
    # 이 통화가 무엇에 도전하는지 지금 박아 둔다. 통화 도중에 단계가 바뀌더라도
    # 이 판의 목표는 시작 시점 기준으로 남아야 한다.
    current = await relationship.get_stage(
        db, member_id=member_id, character_id=character_id
    )
    call = VideoChatting(
        member_character_id=room.member_character_id,
        member_id=member_id,
        character_id=character_id,
        started_at=datetime.now(timezone.utc),
        status="active",
        mission_stage=min(current + 1, relationship.GIRLFRIEND_STAGE),
    )
    db.add(call)
    await db.flush()
    # 통화 한 판이 챕터 한 판이다. 지난 판이 열려 있으면 접는다 — 안 접으면 남은
    # 턴과 대화 맥락을 지난 판에서 물려받는다. 위에서 이전 run의 종료를 확인한다.
    events.record("call.start", member_id=member_id, character_id=character_id)
    character = await db.scalar(select(Character).where(Character.id == character_id))
    if character is not None and character.chat_enabled:
        await finalization.create_call_intent(db, call_id=call.id)
    # 지난 통화에서 뭘 연달아 썼는지는 새 통화에 들고 가지 않는다.
    clip_picker.forget(member_id, character_id)
    db.add(
        ChattingHistory(
            chatting_room_id=room.id,
            video_chatting_id=call.id,
            sender_type="system",
            message_type="call_start",
            occurred_at=call.started_at,
        )
    )
    await db.flush()
    return call


@dataclass(frozen=True)
class EndedCall:
    """끝난 통화 + 그 판의 정산 결과."""

    call: VideoChatting
    #: 캐릭터의 마지막 대사(수락·거절). chat-svc 가 판정과 함께 쓴다.
    final_dialogue: str | None = None
    reason_codes: tuple[str, ...] = ()


async def abandon_call(db: AsyncSession, *, member_id: int, call_id: int) -> None:
    await finalization.begin_write(db)
    call = await db.get(VideoChatting, call_id)
    if call is None or call.member_id != member_id:
        return
    await _lock_call_pair(db, member_id, call.character_id)
    call = await finalization._call(db, call_id)
    if call.status == "ended":
        return
    intent = await finalization.check_lifecycle_conflict(db, call_id)
    character = await db.get(Character, call.character_id)
    run_id = intent.run_id if intent and character and character.chat_enabled else None
    call.ended_at = datetime.now(timezone.utc)
    call.status = "ended"
    if intent is not None:
        intent.end_reason = "ABANDONED_REENTRY"
        if intent.run_id is None:
            intent.end_requested_at = call.ended_at
            if intent.session_requested_at is None:
                intent.completed_at = call.ended_at
    if run_id:
        await finalization.request_exact_run_cleanup(db, run_id=run_id)
    await db.commit()


def _settlement_unavailable():
    return HTTPException(
        503,
        detail={
            "code": "CHAT_SETTLEMENT_UNAVAILABLE",
            "retryable": True,
            "message": "통화 결과를 아직 확인할 수 없습니다. 잠시 후 다시 시도해 주세요.",
        },
        headers={"Retry-After": "1"},
    )


async def active_call_for(
    db: AsyncSession, *, member_id: int, call_id: int
) -> VideoChatting | None:
    """그 통화가 **이 회원의 것이고 아직 살아 있으면** 돌려준다. 아니면 None.

    통화 안에서만 열려야 하는 기능(받아쓰기 등)이 붙는 자리다. 소유자와 생존을
    함께 보는 이유는 둘 중 하나만 보면 각각 구멍이 나기 때문이다.

        소유자만 본다   →  끝난 통화의 id 로 영원히 쓸 수 있다
        생존만 본다     →  남의 활성 통화 id 를 찍어 쓸 수 있다

    이 함수에 묶어 두면 게스트 한도(`GUEST_CALL_LIMIT`)가 **저절로 따라온다.**
    게스트는 통화를 3번밖에 못 여니, 통화에 묶인 기능도 그 안에서만 쓸 수 있다.
    한도를 여기서 다시 세지 않는 이유이기도 하다 — 두 곳에서 세면 언젠가 갈린다.
    """
    call = await db.get(VideoChatting, call_id)
    if call is None or call.member_id != member_id or call.status != "active":
        return None
    return call


async def end_call(
    db: AsyncSession,
    *,
    member_id: int,
    call_id: int,
    mission_cleared: bool | None = None,
) -> EndedCall:
    del mission_cleared
    # One end request owns one call. The run id is unknown until this transaction
    # reads it, and it stays null rather than being guessed.
    command_stages.bind(request_id=current_request_id(), call_id=call_id)
    # This is where the 45 second end contract starts counting, so a retry that
    # claims this call later can report its own deadline against this arrival.
    command_stages.note_first_request()
    return await _end_call(db, member_id=member_id, call_id=call_id)


def _ended(call, state) -> EndedCall:
    """Build the response once the settlement is already known.

    `response_end` measures only this construction. It is a sibling of
    `intent_commit` and `observer_wait`, never their parent, so a reducer may
    add the three without counting the same wall time twice.
    """
    with command_stages.phase("response_end", command_kind="end"):
        settlement = state.settlement if state is not None else None
        return EndedCall(
            call,
            settlement.final_dialogue if settlement else None,
            settlement.reason_codes if settlement else (),
        )


async def _end_call(db: AsyncSession, *, member_id: int, call_id: int) -> EndedCall:
    await finalization.begin_write(db)
    call = await db.get(VideoChatting, call_id)
    if call is None or call.member_id != member_id:
        raise HTTPException(404, detail="통화를 찾을 수 없습니다.")
    await _lock_call_pair(db, member_id, call.character_id)
    call = await finalization._call(db, call_id)
    character = await db.get(Character, call.character_id)
    if call.status == "ended":
        state = await finalization.read_call_state(db, call_id=call_id)
        command_stages.rebind(run_id=state.run_id)
        if character is not None and character.chat_enabled and state.run_id:
            intent = await finalization._intent(db, call_id)
            run = await finalization._run(db, state.run_id)
            confirmed_unjudged = (
                intent.end_reason == "USER_END" and run.state == "succeeded"
                and run.close_without_settlement and run.completed_at is not None
            )
            if intent.completed_at is None or (state.settlement is None and not confirmed_unjudged):
                raise _settlement_unavailable()
        return _ended(call, state)
    if character is None or not character.chat_enabled:
        call.status = "ended"
        call.ended_at = datetime.now(timezone.utc)
        room = await _room_for(db, member_id, call.character_id)
        if room is not None:
            db.add(
                ChattingHistory(
                    chatting_room_id=room.id,
                    video_chatting_id=call.id,
                    sender_type="system",
                    message_type="call_end",
                    occurred_at=call.ended_at,
                )
            )
        await db.flush()
        return _ended(call, None)
    with command_stages.phase("intent_commit", command_kind="end"):
        state = await finalization.request_call_end(
            db, member_id=member_id, call_id=call_id, now=datetime.now(timezone.utc)
        )
        # Durable acceptance is committed before the request waits or starts remote work.
        intent = await finalization._intent(db, call_id)
        accepted = intent is not None and intent.end_requested_at is not None
        await db.commit()
    command_stages.rebind(run_id=state.run_id)
    # The run id is only known now, so the arrival recorded under the call id is
    # republished under it. The value is the original arrival, not this instant:
    # finalization dispatch usually knows only the run id, and re-reading the
    # clock here would hide acceptance, lock and commit delay from its deadline.
    command_stages.note_first_request()
    if not state.completed and not accepted:
        raise _settlement_unavailable()
    if not state.completed:
        # The intent is durable; this request now does the first dispatch pass
        # for it rather than waiting for a fixed consumer to reach it. When Chat
        # settles the command at admission the observer wait below returns at
        # once, because the completion was applied on this same path.
        await finalization_worker.dispatch_inline(
            async_sessionmaker(db.bind, expire_on_commit=False), run_id=state.run_id
        )
    if not state.completed:
        # Observation holds no database, execution or HTTP permit. It is recorded
        # as its own phase so a reducer never charges this wait to DB occupancy.
        with command_stages.phase("observer_wait", command_kind="end"):
            state = await finalization_worker.wait_for_call_end(
                async_sessionmaker(db.bind, expire_on_commit=False),
                member_id=member_id,
                call_id=call_id,
                timeout_seconds=get_settings().chat_svc_turn_timeout_seconds,
            )
    if not state.completed:
        raise _settlement_unavailable()
    # Refresh after worker commits: the pre-wait identity map is stale.
    await db.refresh(call)
    return _ended(call, state)
