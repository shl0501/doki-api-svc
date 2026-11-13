from app.services.character.chat_svc_http import ChatSvcClients
import logging
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timezone

from sqlalchemy import func, select, tuple_
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import selectinload

from app.config import get_settings
from app.models.character.character import Character
from app.models.character.character_photo import CharacterPhoto, PhotoAccessTier
from app.models.chatting.chatting_history import ChattingHistory
from app.models.chatting.chatting_media import ChattingMedia
from app.models.chatting.chatting_room import ChattingRoom
from app.models.chatting.video_chatting import VideoChatting, VideoChattingStatus
from app.models.media.file_store import FileStore
from app.services.character import clip_picker, relationship
from app.services.character.photo import ORIGINAL, PHOTO_MESSAGE_TYPE, unlocked_photo_ids
from app.services.character.run_open import settlement_wait_timeout
from app.services.pricing import viewer_pays_nothing
from app.services.web_free import photo_unlock_is_free
from app.services.character.profile_photo import profile_photo_urls
from app.services.chatting_room import get_or_create_room
from app.services.media.blur import blurred_thumb_urls
from app.services.chat_stream.retrieval import (
    GenerationCache,
    HistoryMessage,
    hydrate_history,
    hydrate_history_page,
    reconcile_turns,
)
from app.services.common.cursor import InvalidCursor, decode_cursor, encode_cursor
from app.services.common import command_stages
from app.services.conversation import finalization, finalization_worker
from app.services.conversation.errors import (
    CallClosed,
    CallNotFound,
    ChatSettlementUnavailable,
    GuestCallLimitReached,
)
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
    """프로필에서 바로 통화해도 관계 행과 대화방을 먼저 준비한다.

    이 자리에는 예전에 조회 후 삽입 경합으로 `uq_member_character_pair` 위반 500 이
    났던 이력이 있다 — 남이 먼저 그 쌍을 넣으면 통화 시작이 죽고, 앱은 callID 를
    못 받아 고백 버튼이 통화 내내 비활성으로 남았다. 세이브포인트 + 재조회 방어는
    이제 `services.chatting_room` 한 곳에 있고 채팅 턴 경로와 함께 그걸 쓴다.
    """
    return await get_or_create_room(db, member_id=member_id, character_id=character_id)


async def list_conversations(
    chat: ChatSvcClients,
    db: AsyncSession, member_id: int, *, adult: bool = False, locale: str = "ko"
) -> list[dict]:
    session_factory = async_sessionmaker(db.bind, expire_on_commit=False)
    retrieval_cache: GenerationCache = {}
    # Authentication may have opened a read transaction on the request session.
    # Close it before the finite Chat lookup; retrieval uses its own short DB units.
    await db.commit()
    if not get_settings().chat_event_driven_recovery_enabled:
        await reconcile_turns(
            chat,
            session_factory, member_id=member_id, strict=False, cache=retrieval_cache
        )
    rooms = list(
        await db.scalars(
            select(ChattingRoom)
            .join(Character, Character.id == ChattingRoom.character_id)
            .options(selectinload(ChattingRoom.character))
            .where(
                ChattingRoom.member_id == member_id,
                (
                    Character.audience_rating.in_(("ALL", "ADULT"))
                    if adult
                    else Character.audience_rating == "ALL"
                ),
            )
        )
    )
    # 목록 아바타에 쓸 프로필 사진. 방마다 따로 조회하면 N+1 이라 한 번에 모은다.
    photos = await profile_photo_urls(db, [room.character_id for room in rooms])
    from app.services.character.profile_fields import localized_profile_fields

    profile_fields = await localized_profile_fields(db, [room.character_id for room in rooms], locale)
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
        hidden_at = room.hidden_at
        if hidden_at is not None and hidden_at.tzinfo is None:
            hidden_at = hidden_at.replace(tzinfo=timezone.utc)
        if hidden_at is not None:
            # 목록에서 지운 방은 회원이나 캐릭터가 새로 남긴 행이 있어야 다시 보인다 — 통화
            # 시작·종료·이탈 마커는 통화 쪽 일이라 방을 되살리지 않는다.
            spoken = await db.scalar(
                select(ChattingHistory)
                .where(
                    ChattingHistory.chatting_room_id == room.id,
                    ChattingHistory.sender_type.in_(("user", "character")),
                )
                .order_by(order_time.desc(), ChattingHistory.id.desc())
                .limit(1)
            )
            if spoken is None or _utc_logical_time(spoken) <= hidden_at:
                continue
        pending_call = await db.scalar(
            select(VideoChatting.id).where(
                VideoChatting.member_id == member_id,
                VideoChatting.character_id == room.character_id,
                VideoChatting.status == VideoChattingStatus.REQUESTED,
            )
        )
        # 정산·포기 전인 열린 통화 — 이어하기 배지용. chat-svc 왕복 없이 우리 행만 읽는다.
        active_call = await db.scalar(
            select(VideoChatting)
            .where(
                VideoChatting.member_id == member_id,
                VideoChatting.character_id == room.character_id,
                VideoChatting.status == VideoChattingStatus.ACTIVE,
            )
            .order_by(VideoChatting.id.desc())
            .limit(1)
        )
        out.append(
            {
                "character_id": room.character_id,
                "character_name": profile_fields.get(room.character_id, {}).get("name") or (room.character.name if room.character else None),
                "handle": room.character.handle if room.character else None,
                "preview": None,
                "last_message_at": _utc_logical_time(last) if last else None,
                "urgent": pending_call is not None,
                "profile_photo_url": photos.get(room.character_id),
                "stage": stages.get(room.character_id, 0),
                "is_pinned": room.is_pinned,
                "notifications_muted": room.notifications_muted,
                "active_call": (
                    {
                        "call_id": active_call.id,
                        "mission_stage": active_call.mission_stage,
                        "started_at": active_call.started_at,
                    }
                    if active_call is not None
                    else None
                ),
            }
        )
        if last is not None:
            latest_rows.append(last)
    await db.commit()
    if latest_rows:
        if get_settings().chat_event_driven_recovery_enabled:
            hydrated = await hydrate_history_page(chat, session_factory, latest_rows, member_id=member_id)
        else:
            hydrated = await hydrate_history(
                chat,
                session_factory, latest_rows, member_id=member_id, cache=retrieval_cache,
            )
        previews = {row.id: row.content for row in hydrated}
        for conversation, latest in zip(
            (item for item in out if item["last_message_at"] is not None), latest_rows
        ):
            conversation["preview"] = previews[latest.id]
    out.sort(key=lambda c: (c["is_pinned"], c["last_message_at"] is not None, c["last_message_at"] or datetime.min.replace(tzinfo=timezone.utc)), reverse=True)
    return out


def decode_message_cursor(cursor: str) -> tuple[int, datetime | None]:
    """대화 메시지 목록 cursor 를 `(id, occurred_at)` 로 읽는다. 읽을 수 없으면 `InvalidCursor`(400)."""
    payload = decode_cursor(cursor)
    try:
        raw_id = payload["id"]
        if (
            isinstance(raw_id, bool)
            or not isinstance(raw_id, int)
            or not 1 <= raw_id <= _MAX_BIGINT
        ):
            raise ValueError("invalid cursor id")
        occurred_at = None
        if "occurred_at" in payload:
            occurred_at = datetime.fromisoformat(payload["occurred_at"])
            if occurred_at.utcoffset() is None:
                raise ValueError("timezone-naive cursor")
    except (KeyError, OverflowError, TypeError, ValueError):
        raise InvalidCursor() from None
    return raw_id, occurred_at


_MAX_BIGINT = 2**63 - 1


async def list_messages(
    chat: ChatSvcClients,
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
            chat,
            session_factory,
            member_id=member_id,
            character_id=character_id,
            strict=False,
            cache=retrieval_cache,
        )
    room = await _room_for(db, member_id, character_id)
    if cursor_id is not None:
        if room is None:
            raise InvalidCursor()
        cursor_row = await db.scalar(
            select(ChattingHistory).where(
                ChattingHistory.id == cursor_id,
                ChattingHistory.chatting_room_id == room.id,
            )
        )
        if cursor_row is None:
            raise InvalidCursor()
        actual_cursor_time = _utc_logical_time(cursor_row)
        if cursor_occurred_at is None:
            cursor_occurred_at = actual_cursor_time
        elif cursor_occurred_at != actual_cursor_time:
            raise InvalidCursor()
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
            chat,
            session_factory,
            rows,
            member_id=member_id,
        )
    else:
        hydrated = await hydrate_history(
            chat,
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

    잠긴 사진의 원본 URL 은 주지 않는다. 대신 흐린 사본을 `preview_url` 로 준다.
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
    # 해외 접속자 무료면 해금 기록 없이 연다(가격 0).
    # 웹은 잠금은 그대로 두고 가격만 0 으로 낸다 — 0 크레딧 해금이 행을 남겨 연다(`web_free`).
    free = await viewer_pays_nothing(db)

    def is_locked(photo) -> bool:
        return photo.access_tier == PhotoAccessTier.PAID and not free and photo.id not in unlocked

    previews = await blurred_thumb_urls(
        db, [photo.media_id for _, photo, _ in pairs if is_locked(photo)]
    )

    out: dict[int, dict] = {}
    for history_id, photo, fs in pairs:
        is_paid = photo.access_tier == PhotoAccessTier.PAID
        locked = is_locked(photo)
        out[history_id] = {
            "photo_id": photo.id,
            "title": photo.title,
            "locked": locked,
            "unlock_cost": 0 if (free or photo_unlock_is_free()) and is_paid else photo.unlock_cost,
            "url": None if locked else storage.media_url(fs.key),
            "preview_url": previews.get(photo.media_id) if locked else None,
        }
    return out


def _ledger_liveness(run):
    """우리 원장만으로 판정되는 run 생존 상태. 모르면 None(chat-svc 를 묻는다).

    정산이 끝난 run(`succeeded`)의 통화가 아직 active 면 사용자가 `/end` 를 안 누른 것이다 —
    턴을 다 써 자동 정산된 판이 여기 온다. 같은 통화로 돌아가 `/end` 만 남긴다(결과 화면).
    정리 대기가 고정된 run 은 끝난 판이다.
    """
    from app.services.character.chat_svc import RunLiveness

    if run.state == "succeeded":
        return RunLiveness("awaiting_finalize")
    if run.close_without_settlement:
        return RunLiveness("terminal")
    return None


async def _spoken_in_call(db: AsyncSession, room: ChattingRoom, call: VideoChatting) -> bool:
    """이 통화가 열린 뒤 사용자 발화가 하나라도 기록됐는가."""
    started = call.started_at
    if started is None:
        return False
    if started.tzinfo is None:
        started = started.replace(tzinfo=timezone.utc)
    count = await db.scalar(
        select(func.count())
        .select_from(ChattingHistory)
        .where(
            ChattingHistory.chatting_room_id == room.id,
            ChattingHistory.sender_type == "user",
            ChattingHistory.created_at >= started,
        )
    )
    return bool(count)


@dataclass(frozen=True)
class StartedCall:
    """통화 시작 결과. `resumed` 는 살아 있는 지난 통화로 돌아갔고 그 run 에 사용자 발화가
    한 번이라도 있을 때만 True 다 — 오프닝만 듣고 나간 판은 재시도와 같아서 False."""

    call: VideoChatting
    resumed: bool = False
    #: 이번 요청이 새 통화 행을 만들었다. 스테이지 도전 값은 이때만 받는다(`call_billing`).
    created: bool = False


async def start_call(
    chat: ChatSvcClients,
    db: AsyncSession, *, member_id: int, character_id: int
) -> VideoChatting:
    """`start_or_resume_call` 의 통화 행만. 기존 호출자·테스트 호환용."""
    result = await start_or_resume_call(chat, db, member_id=member_id, character_id=character_id)
    return result.call


async def start_or_resume_call(
    chat: ChatSvcClients,
    db: AsyncSession, *, member_id: int, character_id: int
) -> StartedCall:
    await finalization.begin_write(db)
    # React 개발 모드나 네트워크 재시도가 같은 요청을 동시에 보낼 수 있다. 조회부터
    # 생성까지 한 쌍씩 직렬화해야 둘 다 "active 없음"을 보고 두 행을 만들지 않는다.
    await _lock_call_pair(db, member_id, character_id)
    from app.services.character import admin_calls

    admin_stage = None
    if await admin_calls.enabled(db, member_id):
        admin_stage = await admin_calls.free_stage(db, character_id)
        if admin_stage is None:
            raise admin_calls.NormalCallNotReady()
    room = await _ensure_room(db, member_id, character_id)
    existing = await db.scalar(
        select(VideoChatting).where(
            VideoChatting.member_id == member_id,
            VideoChatting.character_id == character_id,
            VideoChatting.status == VideoChattingStatus.ACTIVE,
        )
    )
    # 관리자가 예전에 시작한 미션 판을 일반 통화로 가장해 이어 받지 않는다.
    # 기존 포기 경로가 정확한 run만 정리하며 관계 단계/성공 판정은 만들지 않는다.
    if existing is not None and admin_stage is not None and existing.character_stage_id != admin_stage.id:
        await abandon_call(db, member_id=member_id, call_id=existing.id)
        return await start_or_resume_call(chat, db, member_id=member_id, character_id=character_id)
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
            # LLD-C §6: 플래그가 켜져 있으면 SETTLEMENT_WAIT_SECONDS 만 기다린다.
            timeout_seconds=settlement_wait_timeout(),
            purpose="session",
        )
        if not ready:
            raise _settlement_unavailable()
        return await start_or_resume_call(chat, db, member_id=member_id, character_id=character_id)
    if existing is not None:
        # 통화 화면에 다시 들어온 것은 **같은 판**이다(2026-09-22 이어하기 결정,
        # docs/superpowers/specs/2026-09-22-resumable-call-design.md). 정산(/end)이나
        # 포기(/abandon) 전까지 통화는 active 로 남고, 재진입은 같은 call_id·같은 run 으로
        # 돌아가 남은 턴을 이어 쓴다. 기한은 없다.
        #
        # 예외는 판이 이미 끝난 경우뿐이다 — chat-svc 가 run 을 닫았거나(터미널), 우리 원장에
        # 정리 대기가 고정돼 있으면 지난 판을 접고 새 판을 연다. 우리 원장이 답을 아는 경우
        # (정산 완료·정리 대기)는 chat-svc 를 묻지 않고, 모를 때만 스냅샷 한 번
        # (`run_liveness`)으로 판정한다. 조회 실패는 '모른다'라 판을 접을 근거가 아니다.
        #
        # run 이 아직 안 묶였으면 오프닝 전 중복 요청(재시도)이라 그대로 돌려준다.
        if intent is None or intent.run_id is None:
            return StartedCall(existing)
        from app.services.character import chat_svc

        existing_id = existing.id
        old_run = await finalization._run(db, intent.run_id)
        liveness = _ledger_liveness(old_run)
        if liveness is None:
            # 원격 조회 동안 트랜잭션(=pair lock)을 잡고 있지 않는다. 돌아와서 다시 잡고
            # 통화·intent·run 을 재조회한다 — 그 사이 다른 요청이 접었거나 종료를 접수했을
            # 수 있다(잠금 순서: pair → call → intent → run).
            await db.commit()
            remote = await chat_svc.run_liveness(chat, member_id, intent.run_id)
            await _lock_call_pair(db, member_id, character_id)
            existing = await finalization._call(db, existing_id)
            if existing is None or existing.status != VideoChattingStatus.ACTIVE:
                return await start_or_resume_call(
                    chat,
                    db, member_id=member_id, character_id=character_id
                )
            intent = await finalization.check_lifecycle_conflict(db, existing_id)
            if intent is None or intent.run_id is None:
                return StartedCall(existing)
            old_run = await finalization._run(db, intent.run_id)
            liveness = _ledger_liveness(old_run) or remote
            room = await _ensure_room(db, member_id, character_id)
        if liveness.state != "terminal":
            if liveness.turns_used is not None:
                resumed = liveness.turns_used > 0
            else:
                # 스냅샷이 없으면(정산 완료·조회 실패) 우리 기록으로 가른다 — 이 통화 동안
                # 사용자 발화가 하나라도 있었는가.
                resumed = await _spoken_in_call(db, room, existing)
            return StartedCall(existing, resumed=resumed)
        from app.models.character.character_stage import CharacterStage

        chapter = await db.scalar(
            select(CharacterStage).where(
                CharacterStage.character_id == character_id,
                CharacterStage.stage_uid == old_run.stage_uid,
            )
        )
        if chapter is not None and chapter.turn_limit is None:
            # 정산이 없는 FREE_CHAT — 지난 run 의 정리만 고정하고 새 판을 연다.
            intent.end_reason = "ABANDONED_REENTRY"
            await finalization.close_call(
                db, call=existing, now=datetime.now(timezone.utc)
            )
            await finalization.request_exact_run_cleanup(db, run_id=old_run.run_id)
            await db.commit()
            return await start_or_resume_call(
                chat,
                db, member_id=member_id, character_id=character_id
            )
        if old_run.state != "succeeded" and not old_run.close_without_settlement:
            # 게이트 챕터의 끝난 run 은 결과를 우리 원장에 반영한 뒤에야 다음 판을 연다.
            await finalization.request_run(db, run_id=old_run.run_id, force=True)
            await db.commit()
            ready = await finalization_worker.wait_for_pair(
                async_sessionmaker(db.bind, expire_on_commit=False),
                member_id=member_id,
                character_id=character_id,
                timeout_seconds=settlement_wait_timeout(),
                purpose="session",
            )
            if not ready:
                raise _settlement_unavailable()
            await _lock_call_pair(db, member_id, character_id)
            existing = await finalization._call(db, existing_id)
            if existing is None or existing.status != VideoChattingStatus.ACTIVE:
                return await start_or_resume_call(
                    chat,
                    db, member_id=member_id, character_id=character_id
                )
            await finalization.check_lifecycle_conflict(db, existing_id)
            room = await _ensure_room(db, member_id, character_id)
        await finalization.close_call(
            db, call=existing, now=datetime.now(timezone.utc)
        )
    # 이어하기는 횟수를 쓰지 않는다. 새 통화 행을 만들 때만 체험 한도를 검사한다.
    if await guest_limits.is_guest(db, member_id):
        used = await guest_limits.calls_used(db, member_id)
        limit = await guest_limits.call_limit(db)
        if used >= limit:
            raise GuestCallLimitReached(limit=limit, used=used)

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
        status=VideoChattingStatus.ACTIVE,
        mission_stage=min(current + 1, relationship.GIRLFRIEND_STAGE),
        character_stage_id=admin_stage.id if admin_stage is not None else None,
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
    return StartedCall(call, created=True)


@dataclass(frozen=True)
class EndedCall:
    """끝난 통화 + 그 판의 정산 결과."""

    call: VideoChatting
    #: 캐릭터의 마지막 대사(수락·거절). chat-svc 가 판정과 함께 쓴다.
    final_dialogue: str | None = None
    reason_codes: tuple[str, ...] = ()


@dataclass(frozen=True)
class CallSessionView:
    """chat-svc run 스냅샷의 투영. 전사는 저쪽 `messages` 를 그대로 옮긴다."""

    run_status: str
    turns_used: int | None
    turns_remaining: int | None
    turn_limit: int | None
    #: (turn_no, role, text). role 은 user|character 만.
    messages: tuple[tuple[int, str, str], ...]
    #: 이 판의 호감도. 재진입 화면이 게이지를 0 이 아니라 지금 점수로 그리게 한다.
    affinity: "CallAffinityView | None" = None


@dataclass(frozen=True)
class CallAffinityView:
    """chat-svc 스냅샷 `affinity` 블록 중 게이지에 필요한 것. 원장의 정본은 저쪽이다."""

    score: int
    target: int
    last_turn_no: int | None = None
    last_turn_total: int | None = None
    top_category: str | None = None


def _affinity_view(block: object) -> CallAffinityView | None:
    """모양이 어긋나면 None — 게이지를 못 채울 뿐 전사·턴은 그대로 돌려준다."""
    if not isinstance(block, dict):
        return None
    score, target = block.get("score"), block.get("target")
    if type(score) is not int or type(target) is not int or target <= 0:
        return None
    last = block.get("lastTurn")
    last = last if isinstance(last, dict) else {}
    top = last.get("topCategory")
    return CallAffinityView(
        score=score,
        target=target,
        last_turn_no=last.get("turnNo") if type(last.get("turnNo")) is int else None,
        last_turn_total=last.get("turnTotal") if type(last.get("turnTotal")) is int else None,
        top_category=top if isinstance(top, str) else None,
    )


@dataclass(frozen=True)
class CallDetail:
    """GET /calls/{id}. 통화 + 묶인 run 세션 + (끝났으면) 정산 결과."""

    call: VideoChatting
    session: CallSessionView | None
    final_dialogue: str | None = None
    reason_codes: tuple[str, ...] = ()


def _session_view(liveness) -> CallSessionView | None:
    body = liveness.body
    if not isinstance(body, dict) or liveness.run_status is None:
        return None
    messages = []
    for m in body.get("messages") or []:
        if not isinstance(m, dict):
            continue
        turn_no, role, text = m.get("turnNo"), m.get("role"), m.get("text")
        if role not in ("user", "character") or not isinstance(text, str):
            continue
        if type(turn_no) is not int:
            continue
        messages.append((turn_no, role, text))
    return CallSessionView(
        run_status=liveness.run_status,
        turns_used=liveness.turns_used,
        turns_remaining=liveness.turns_remaining,
        turn_limit=liveness.turn_limit,
        messages=tuple(messages),
        affinity=_affinity_view(body.get("affinity")),
    )


async def read_call_detail(
    chat: ChatSvcClients,
    db: AsyncSession, *, member_id: int, call_id: int
) -> CallDetail:
    """소유자의 통화 하나를 run 세션과 함께 읽는다. 남의 통화·없는 통화는 404.

    끝난 통화도 전사를 돌려준다 — 결과 화면 재조회와 지난 통화 열람이 같은 경로다.
    run 이 없거나(오프닝 전) chat-svc 를 못 읽으면 session 은 None 이고 나머지는 정상이다.
    """
    from app.services.character import chat_svc

    call = await db.get(VideoChatting, call_id)
    if call is None or call.member_id != member_id:
        raise CallNotFound()
    state = await finalization.read_call_state(db, call_id=call_id)
    settlement = state.settlement
    # 원격 조회 동안 읽기 트랜잭션을 들고 있지 않는다.
    await db.commit()
    session = None
    if state.run_id:
        session = _session_view(await chat_svc.run_liveness(chat, member_id, state.run_id))
    return CallDetail(
        call,
        session,
        settlement.final_dialogue if settlement else None,
        settlement.reason_codes if settlement else (),
    )


async def abandon_call(db: AsyncSession, *, member_id: int, call_id: int) -> None:
    await finalization.begin_write(db)
    call = await db.get(VideoChatting, call_id)
    if call is None or call.member_id != member_id:
        return
    await _lock_call_pair(db, member_id, call.character_id)
    call = await finalization._call(db, call_id)
    if call.status == VideoChattingStatus.ENDED:
        return
    intent = await finalization.check_lifecycle_conflict(db, call_id)
    character = await db.get(Character, call.character_id)
    run_id = intent.run_id if intent and character and character.chat_enabled else None
    await finalization.close_call(db, call=call, now=datetime.now(timezone.utc))
    if intent is not None:
        intent.end_reason = "ABANDONED_REENTRY"
        if intent.run_id is None:
            intent.end_requested_at = call.ended_at
            if intent.session_requested_at is None:
                intent.completed_at = call.ended_at
    if run_id:
        await finalization.request_exact_run_cleanup(db, run_id=run_id)
    await db.commit()


async def leave_call(db: AsyncSession, *, member_id: int, call_id: int) -> None:
    """통화 화면 이탈. 통화는 active 로, run 은 열린 채로 둔다 — 다음 진입이 같은 판이다.

    남는 것은 타임라인의 `call_leave` system 마커뿐이다. 남의 통화·이미 끝난 통화는
    조용히 무시한다(멱등). 클라이언트는 응답을 기다리지 않으므로 호출이 유실돼도
    데이터는 깨지지 않는다.
    """
    await finalization.begin_write(db)
    call = await db.get(VideoChatting, call_id)
    if call is None or call.member_id != member_id:
        return
    await _lock_call_pair(db, member_id, call.character_id)
    call = await finalization._call(db, call_id)
    if call is None or call.status != VideoChattingStatus.ACTIVE:
        return
    room = await _room_for(db, member_id, call.character_id)
    if room is None:
        return
    db.add(
        ChattingHistory(
            chatting_room_id=room.id,
            video_chatting_id=call.id,
            sender_type="system",
            message_type="call_leave",
            occurred_at=datetime.now(timezone.utc),
        )
    )
    await db.flush()
    events.record("call.leave", member_id=member_id, character_id=call.character_id)


def _settlement_unavailable() -> ChatSettlementUnavailable:
    return ChatSettlementUnavailable()


async def active_call_for(
    db: AsyncSession, *, member_id: int, call_id: int
) -> VideoChatting | None:
    """그 통화가 **이 회원의 것이고 아직 살아 있으면** 돌려준다. 아니면 None.

    통화 안에서만 열려야 하는 기능(받아쓰기 등)이 붙는 자리다. 소유자와 생존을
    함께 보는 이유는 둘 중 하나만 보면 각각 구멍이 나기 때문이다.

        소유자만 본다   →  끝난 통화의 id 로 영원히 쓸 수 있다
        생존만 본다     →  남의 활성 통화 id 를 찍어 쓸 수 있다

    이 함수에 묶어 두면 게스트 한도(`guest.call_limit`)가 **저절로 따라온다.**
    게스트는 통화를 3번밖에 못 여니, 통화에 묶인 기능도 그 안에서만 쓸 수 있다.
    한도를 여기서 다시 세지 않는 이유이기도 하다 — 두 곳에서 세면 언젠가 갈린다.
    """
    call = await db.get(VideoChatting, call_id)
    if call is None or call.member_id != member_id or call.status != VideoChattingStatus.ACTIVE:
        return None
    return call


async def end_call(
    chat: ChatSvcClients,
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
    return await _end_call(chat, db, member_id=member_id, call_id=call_id)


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


async def _end_call(chat: ChatSvcClients, db: AsyncSession, *, member_id: int, call_id: int) -> EndedCall:
    await finalization.begin_write(db)
    call = await db.get(VideoChatting, call_id)
    if call is None or call.member_id != member_id:
        raise CallNotFound()
    await _lock_call_pair(db, member_id, call.character_id)
    call = await finalization._call(db, call_id)
    character = await db.get(Character, call.character_id)
    state = await finalization.read_call_state(db, call_id=call_id)
    if state.failure_code:
        raise CallClosed(state.failure_code)
    if call.status == VideoChattingStatus.ENDED:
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
        await finalization.close_call(db, call=call, now=datetime.now(timezone.utc))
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
            chat,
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
    if state.failure_code:
        # 사라진 run(RUN_GONE)은 정산이 영영 없다 — 기다리게 하지 않고 닫혔다고 답한다.
        raise CallClosed(state.failure_code)
    if not state.completed:
        raise _settlement_unavailable()
    # Refresh after worker commits: the pre-wait identity map is stale.
    await db.refresh(call)
    return _ended(call, state)
