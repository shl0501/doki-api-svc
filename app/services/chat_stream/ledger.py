from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone

from sqlalchemy import case, delete, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.exc import IntegrityError

from app.models.chatting.chat_stream_turn import ChatStreamTurn
from app.services.chat_stream.types import StreamTurnStatus


@dataclass(frozen=True, slots=True)
class AdmitTurnResult:
    turn: ChatStreamTurn
    created: bool


class ClientMessageIdReused(ValueError):
    pass


_TERMINAL_STATUSES = frozenset({StreamTurnStatus.COMPLETED, StreamTurnStatus.FAILED})


def _touch(turn: ChatStreamTurn) -> None:
    turn.updated_at = datetime.now(timezone.utc)


async def _get_turn(db: AsyncSession, turn_id: str) -> ChatStreamTurn:
    turn = await db.get(ChatStreamTurn, turn_id)
    if turn is None:
        raise LookupError(turn_id)
    return turn


class ChatStreamLedger:
    @staticmethod
    async def lookup(
        db: AsyncSession,
        *,
        member_id: int,
        character_id: int,
        chatting_room_id: int,
        client_message_id: str,
        user_message: str,
    ) -> AdmitTurnResult | None:
        normalized_id = client_message_id.strip()
        normalized_message = user_message.strip()
        existing = await db.scalar(
            select(ChatStreamTurn).where(
                ChatStreamTurn.member_id == member_id,
                ChatStreamTurn.client_message_id == normalized_id,
            )
        )
        if existing is None:
            return None
        if (
            existing.character_id != character_id
            or existing.chatting_room_id != chatting_room_id
            or existing.user_message != normalized_message
        ):
            raise ClientMessageIdReused(normalized_id)
        return AdmitTurnResult(existing, False)

    @staticmethod
    async def admit(
        db: AsyncSession,
        *,
        member_id: int,
        character_id: int,
        chatting_room_id: int,
        client_message_id: str,
        user_message: str,
    ) -> AdmitTurnResult:
        normalized_id = client_message_id.strip()
        normalized_message = user_message.strip()
        existing = await ChatStreamLedger.lookup(
            db,
            member_id=member_id,
            character_id=character_id,
            chatting_room_id=chatting_room_id,
            client_message_id=normalized_id,
            user_message=normalized_message,
        )
        if existing is not None:
            return existing
        turn = ChatStreamTurn(
            member_id=member_id,
            character_id=character_id,
            chatting_room_id=chatting_room_id,
            client_message_id=normalized_id,
            user_message=normalized_message,
            status=StreamTurnStatus.PENDING,
        )
        try:
            async with db.begin_nested():
                db.add(turn)
                await db.flush()
        except IntegrityError:
            existing = await ChatStreamLedger.lookup(
                db,
                member_id=member_id,
                character_id=character_id,
                chatting_room_id=chatting_room_id,
                client_message_id=normalized_id,
                user_message=normalized_message,
            )
            if existing is None:
                raise
            return existing
        return AdmitTurnResult(turn, True)

    @staticmethod
    async def bind_run(db: AsyncSession, *, turn_id: str, run_id: str) -> ChatStreamTurn:
        turn = await _get_turn(db, turn_id)
        turn.chat_svc_run_id = run_id
        _touch(turn)
        await db.flush()
        return turn

    @staticmethod
    async def delete_unbound(
        db: AsyncSession,
        *,
        turn_id: str,
        updated_before: datetime | None = None,
    ) -> bool:
        conditions = [
            ChatStreamTurn.id == turn_id,
            ChatStreamTurn.chat_svc_run_id.is_(None),
            ChatStreamTurn.generation_job_id.is_(None),
            ChatStreamTurn.status == StreamTurnStatus.PENDING.value,
            ChatStreamTurn.last_event_id == 0,
        ]
        if updated_before is not None:
            conditions.append(ChatStreamTurn.updated_at <= updated_before)
        result = await db.execute(
            delete(ChatStreamTurn).where(*conditions)
        )
        return result.rowcount == 1

    @staticmethod
    async def owned(
        db: AsyncSession, *, turn_id: str, member_id: int, character_id: int
    ) -> ChatStreamTurn | None:
        return await db.scalar(
            select(ChatStreamTurn).where(
                ChatStreamTurn.id == turn_id,
                ChatStreamTurn.member_id == member_id,
                ChatStreamTurn.character_id == character_id,
            )
        )

    @staticmethod
    async def latest_run_id(
        db: AsyncSession, *, member_id: int, character_id: int
    ) -> str | None:
        """이 사람이 이 캐릭터와 마지막으로 쓴 chat-svc run.

        통화 종료가 판정을 받으려면 run 을 알아야 하는데, journey 의 `activeRunId` 는
        **열린 판만** 알려 준다. 10턴을 다 써서 배경 정산이 이미 닫았으면 그 값이
        비고, 그러면 정작 chat-svc 가 낸 PASS/FAIL 을 못 읽는다.

        chat-svc 정산은 멱등이라 이미 끝난 판도 저장된 결과를 그대로 돌려준다.
        그래서 닫혔든 아니든 마지막 run 을 찾아 그걸로 물어보면 된다.
        """
        return await db.scalar(
            select(ChatStreamTurn.chat_svc_run_id)
            .where(
                ChatStreamTurn.member_id == member_id,
                ChatStreamTurn.character_id == character_id,
                ChatStreamTurn.chat_svc_run_id.is_not(None),
            )
            .order_by(ChatStreamTurn.created_at.desc(), ChatStreamTurn.id.desc())
            .limit(1)
        )

    @staticmethod
    async def advance(
        db: AsyncSession,
        *,
        turn_id: str,
        event_id: int,
        generation_job_id: str | None = None,
    ) -> ChatStreamTurn:
        turn = await _get_turn(db, turn_id)
        if turn.status in _TERMINAL_STATUSES:
            return turn
        values = {
            "last_event_id": case(
                (ChatStreamTurn.last_event_id < event_id, event_id),
                else_=ChatStreamTurn.last_event_id,
            ),
            "status": case(
                (
                    ChatStreamTurn.status == StreamTurnStatus.PENDING.value,
                    StreamTurnStatus.STREAMING.value,
                ),
                else_=ChatStreamTurn.status,
            ),
            "updated_at": datetime.now(timezone.utc),
        }
        if generation_job_id is not None:
            values["generation_job_id"] = generation_job_id
        await db.execute(
            update(ChatStreamTurn)
            .where(
                ChatStreamTurn.id == turn_id,
                ChatStreamTurn.status.in_(
                    (StreamTurnStatus.PENDING.value, StreamTurnStatus.STREAMING.value)
                ),
            )
            .values(values)
        )
        await db.refresh(turn)
        return turn

    @staticmethod
    async def unfinished(db: AsyncSession) -> list[ChatStreamTurn]:
        rows = await db.scalars(
            select(ChatStreamTurn)
            .where(
                ChatStreamTurn.status.in_(
                    (StreamTurnStatus.PENDING.value, StreamTurnStatus.STREAMING.value)
                )
            )
            .order_by(ChatStreamTurn.created_at, ChatStreamTurn.id)
        )
        return list(rows)

    @staticmethod
    async def lock_terminal(db: AsyncSession, *, turn_id: str) -> ChatStreamTurn | None:
        return await db.scalar(
            select(ChatStreamTurn).where(ChatStreamTurn.id == turn_id).with_for_update()
        )

    @staticmethod
    async def mark_terminal(
        db: AsyncSession,
        *,
        turn: ChatStreamTurn,
        event_id: int,
        status: StreamTurnStatus,
    ) -> bool:
        if status not in _TERMINAL_STATUSES:
            raise ValueError("terminal status required")
        if turn.status in _TERMINAL_STATUSES:
            if turn.terminal_event_id is not None and event_id <= turn.terminal_event_id:
                return False
            turn.last_event_id = max(turn.last_event_id, event_id)
            turn.terminal_event_id = event_id
            _touch(turn)
            await db.flush()
            return False
        turn.status = status
        turn.last_event_id = max(turn.last_event_id, event_id)
        turn.terminal_event_id = event_id
        _touch(turn)
        await db.flush()
        return True
