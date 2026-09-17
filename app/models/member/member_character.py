from __future__ import annotations

from typing import TYPE_CHECKING

from datetime import datetime
from typing import Optional

from sqlalchemy import (
    BigInteger,
    DateTime,
    ForeignKey,
    SmallInteger,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base

if TYPE_CHECKING:
    from app.models.character.character import Character
    from app.models.chatting.chatting_room import ChattingRoom
    from app.models.member.member import Member
    from app.models.chatting.video_chatting import VideoChatting


class MemberCharacter(Base):
    """회원↔캐릭터 한 쌍. 이 쌍의 관계 진행 단계를 함께 들고 있다(ADR-0015).

    별도 표를 두지 않은 이유는 채팅 턴이 이미 이 행을 적재하기 때문이다
    (`_get_or_create_room`). 따로 두면 모든 메시지에 조회가 하나 붙는다.
    """

    __tablename__ = "member_character"
    __table_args__ = (
        # 진행 상태가 두 벌이 되면 안 된다. 조회 후 생성이라 동시 요청에 중복이 생길 수 있다.
        UniqueConstraint("member_id", "character_id", name="uq_member_character_pair"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    character_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("character.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    member_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("member.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )

    #: 깬 단계 수. 0=아직 첫 미션 전, 1..3. 3이면 여자친구다.
    #: 되돌아가지 않는다 — 올릴 때 항상 max() 로 갱신한다.
    cleared_stage_count: Mapped[int] = mapped_column(SmallInteger, nullable=False, default=0, server_default="0")
    progress_updated_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))

    character: Mapped["Character"] = relationship(back_populates="member_characters")
    member: Mapped["Member"] = relationship(back_populates="member_characters")
    chatting_rooms: Mapped[list["ChattingRoom"]] = relationship(
        back_populates="member_character",
        cascade="all, delete-orphan",
    )
    video_chattings: Mapped[list["VideoChatting"]] = relationship(
        back_populates="member_character",
        cascade="all, delete-orphan",
    )
