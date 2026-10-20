from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from typing import TYPE_CHECKING, Optional

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    SmallInteger,
    Integer,
    String,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base

if TYPE_CHECKING:
    from app.models.character.character import Character
    from app.models.chatting.chatting_history import ChattingHistory
    from app.models.member.member import Member
    from app.models.member.member_character import MemberCharacter


class VideoChattingStatus(StrEnum):
    """`video_chatting.status` 의 허용 값. DB 의 `ck_video_chatting_status` 와 같은 집합이다.

    `start_call` 은 통화 행을 `ACTIVE` 로 만들고, 종료 경로(`end_call`·`abandon_call`·
    finalization)는 `ENDED` 로 바꾼다. `REQUESTED` 는 대화 목록의 수신 통화 배너가 읽는
    값이다. `DECLINED` 는 아직 쓰는 코드 경로가 없지만(주석·문서에만 있는 값) 통화
    수락·거절이 붙을 자리를 남겨 두려고 집합에 유지한다.
    """

    REQUESTED = "requested"
    ACTIVE = "active"
    ENDED = "ended"
    DECLINED = "declined"


#: CHECK 조건 문자열은 위 Enum 에서 만든다. 값 집합을 두 곳에 손으로 적지 않기 위해서다.
_STATUS_CHECK = "status IN (" + ", ".join(f"'{status.value}'" for status in VideoChattingStatus) + ")"


class VideoChatting(Base):
    __tablename__ = "video_chatting"
    __table_args__ = (
        CheckConstraint(_STATUS_CHECK, name="ck_video_chatting_status"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    member_character_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("member_character.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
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
    #: 이 통화가 도전한 단계(시작 시점 stage + 1). 도중에 stage 가 바뀌어도
    #: 이 통화가 무엇에 도전했는지가 남는다.
    character_stage_id: Mapped[Optional[int]] = mapped_column(BigInteger, ForeignKey("character_stage.id", ondelete="SET NULL"), index=True)
    mission_stage: Mapped[Optional[int]] = mapped_column(SmallInteger)
    #: 종료 시 판정 결과. None 이면 아직 판정 전이다.
    mission_cleared: Mapped[Optional[bool]] = mapped_column(Boolean)

    started_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    ended_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    #: requested|active|ended|declined — `VideoChattingStatus` 참고. NOT NULL 이라
    #: 통화 행을 만드는 코드는 상태를 반드시 지정해야 한다.
    status: Mapped[str] = mapped_column(String(20), nullable=False)
    #: 캐릭터가 사용자 행동을 보고 먼저 건넨 한마디 수와 마지막 시각(`call_aside`).
    #: 무엇을 보고 무슨 말을 했는지는 남기지 않는다 — 간격·횟수 제한만 센다.
    aside_count: Mapped[int] = mapped_column(
        SmallInteger, nullable=False, default=0, server_default="0"
    )
    aside_last_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    #: 여자친구 통화의 분 과금(마이그레이션 147, `services.credit.call_billing`). 1분씩 앞으로
    #: 산다 — `billed_until` 전까지는 이미 낸 시간이다. `billed_minutes` 는 지금까지 산 분 수이고
    #: 다음 1분의 원장 멱등 키(`call:{id}:min:{n}`)의 n 이 된다. 스테이지 통화는 0·NULL 그대로다.
    billed_until: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    billed_minutes: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )

    member_character: Mapped["MemberCharacter"] = relationship(back_populates="video_chattings")
    character: Mapped["Character"] = relationship(back_populates="video_chattings")
    member: Mapped["Member"] = relationship(back_populates="video_chattings")
    log_entries: Mapped[list["ChattingHistory"]] = relationship(
        back_populates="video_chatting",
    )
