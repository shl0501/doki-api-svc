from __future__ import annotations

from typing import TYPE_CHECKING, Optional

from datetime import datetime

from sqlalchemy import BigInteger, Boolean, DateTime, ForeignKey, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base

if TYPE_CHECKING:
    from app.models.character.character import Character
    from app.models.chatting.chatting_history import ChattingHistory
    from app.models.member.member import Member
    from app.models.member.member_character import MemberCharacter


class ChattingRoom(Base):
    __tablename__ = "chatting_room"
    __table_args__ = (
        # 회원·캐릭터 한 쌍에는 방이 하나여야 한다. 예전에는 이 제약이 없었고,
        # 중복 방을 막은 것은 데이터 모델이 아니라 방 생성 경로가 자문 잠금
        # (pg_advisory_xact_lock)을 먼저 잡던 순서였다 — 그 순서가 달라지면
        # 곧바로 중복이 열린다. 제약을 여기에 둬서 저장소가 막게 한다.
        UniqueConstraint(
            "member_id", "character_id", name="uq_chatting_room_member_character"
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    member_character_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("member_character.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    member_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("member.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    character_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("character.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    last_chatting_id: Mapped[Optional[int]] = mapped_column(
        BigInteger,
        ForeignKey("chatting_history.id", ondelete="SET NULL"),
        index=True,
    )
    is_pinned: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default="false")
    notifications_muted: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default="false")
    hidden_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)

    member_character: Mapped["MemberCharacter"] = relationship(back_populates="chatting_rooms")
    member: Mapped["Member"] = relationship(back_populates="chatting_rooms")
    character: Mapped["Character"] = relationship(back_populates="chatting_rooms")
    histories: Mapped[list["ChattingHistory"]] = relationship(
        back_populates="chatting_room",
        cascade="all, delete-orphan",
        foreign_keys="ChattingHistory.chatting_room_id",
    )
