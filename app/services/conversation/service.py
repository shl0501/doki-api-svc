from datetime import datetime, timezone

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models.character.character_photo import CharacterPhoto, PhotoAccessTier
from app.models.chatting.chatting_history import ChattingHistory
from app.models.chatting.chatting_media import ChattingMedia
from app.models.chatting.chatting_room import ChattingRoom
from app.models.media.file_store import FileStore
from app.models.media.media import Media
from app.models.video.video_chatting import VideoChatting
from app.services.character.photo import ORIGINAL, unlocked_photo_ids
from app.services.character.profile_photo import profile_photo_urls
from app.services.character.photo_plan import PHOTO_MESSAGE_TYPE
from app.services.common.cursor import encode_cursor
from app.services.storage import s3 as storage


async def _room_for(db: AsyncSession, member_id: int, character_id: int) -> ChattingRoom | None:
    return await db.scalar(
        select(ChattingRoom).where(
            ChattingRoom.member_id == member_id,
            ChattingRoom.character_id == character_id,
        )
    )


async def list_conversations(db: AsyncSession, member_id: int) -> list[dict]:
    rooms = list(
        await db.scalars(
            select(ChattingRoom)
            .options(selectinload(ChattingRoom.character))
            .where(ChattingRoom.member_id == member_id)
        )
    )
    # 목록 아바타에 쓸 프로필 사진. 방마다 따로 조회하면 N+1 이라 한 번에 모은다.
    photos = await profile_photo_urls(db, [room.character_id for room in rooms])

    out = []
    for room in rooms:
        last = await db.scalar(
            select(ChattingHistory)
            .where(ChattingHistory.chatting_room_id == room.id)
            .order_by(ChattingHistory.created_at.desc())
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
                "preview": last.content if last else None,
                "last_message_at": last.created_at if last else None,
                "urgent": pending_call is not None,
                "profile_photo_url": photos.get(room.character_id),
            }
        )
    out.sort(key=lambda c: (c["last_message_at"] is not None, c["last_message_at"] or datetime.min.replace(tzinfo=timezone.utc)), reverse=True)
    return out


async def list_messages(
    db: AsyncSession, *, member_id: int, character_id: int, limit: int = 30, cursor_id: int | None = None
) -> tuple[list[ChattingHistory], str | None]:
    room = await _room_for(db, member_id, character_id)
    if room is None:
        return [], None
    stmt = select(ChattingHistory).where(ChattingHistory.chatting_room_id == room.id)
    if cursor_id is not None:
        stmt = stmt.where(ChattingHistory.id < cursor_id)
    stmt = stmt.order_by(ChattingHistory.created_at.desc(), ChattingHistory.id.desc()).limit(limit + 1)
    rows = list(await db.scalars(stmt))
    next_cursor = None
    if len(rows) > limit:
        rows = rows[:limit]
        next_cursor = encode_cursor({"id": rows[-1].id})  # 이 배치에서 가장 오래된 id → 더 과거 로드용
    rows.reverse()  # 표시용 오름차순(오래된→최근)
    return rows, next_cursor


async def photos_for_messages(
    db: AsyncSession, rows: list[ChattingHistory], *, member_id: int | None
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


async def start_call(db: AsyncSession, *, member_id: int, character_id: int) -> VideoChatting:
    room = await _room_for(db, member_id, character_id)
    if room is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="대화방을 찾을 수 없습니다.")
    existing = await db.scalar(
        select(VideoChatting).where(
            VideoChatting.member_id == member_id,
            VideoChatting.character_id == character_id,
            VideoChatting.status == "active",
        )
    )
    if existing is not None:
        return existing
    call = VideoChatting(
        member_character_id=room.member_character_id,
        member_id=member_id,
        character_id=character_id,
        started_at=datetime.now(timezone.utc),
        status="active",
    )
    db.add(call)
    await db.flush()
    db.add(
        ChattingHistory(
            chatting_room_id=room.id,
            video_chatting_id=call.id,
            sender_type="system",
            message_type="call_start",
        )
    )
    await db.flush()
    return call


async def end_call(db: AsyncSession, *, member_id: int, call_id: int) -> VideoChatting:
    call = await db.get(VideoChatting, call_id)
    if call is None or call.member_id != member_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="통화를 찾을 수 없습니다.")
    if call.status == "ended":
        return call  # 이미 종료 — 재마커 방지
    call.ended_at = datetime.now(timezone.utc)
    call.status = "ended"
    room = await _room_for(db, member_id, call.character_id)
    if room is not None:
        db.add(
            ChattingHistory(
                chatting_room_id=room.id,
                video_chatting_id=call.id,
                sender_type="system",
                message_type="call_end",
            )
        )
    await db.flush()
    return call
