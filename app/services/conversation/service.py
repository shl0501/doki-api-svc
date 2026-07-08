from datetime import datetime, timezone

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models.chatting.chatting_history import ChattingHistory
from app.models.chatting.chatting_room import ChattingRoom
from app.models.video.video_chatting import VideoChatting
from app.services.common.cursor import encode_cursor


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
