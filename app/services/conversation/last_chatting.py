from sqlalchemy.ext.asyncio import AsyncSession

from app.models.chatting.chatting_history import ChattingHistory
from app.models.chatting.chatting_room import ChattingRoom
from app.services.conversation.timeline import logical_time


async def advance_last_chatting(
    session: AsyncSession,
    room: ChattingRoom,
    candidate: ChattingHistory,
) -> None:
    await session.flush()
    await session.refresh(candidate)
    current = (
        await session.get(ChattingHistory, room.last_chatting_id)
        if room.last_chatting_id is not None
        else None
    )
    if current is None or (
        logical_time(current),
        current.id,
    ) < (
        logical_time(candidate),
        candidate.id,
    ):
        room.last_chatting_id = candidate.id
