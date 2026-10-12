from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING, Optional

from sqlalchemy import JSON, BigInteger, DateTime, ForeignKey, String, UniqueConstraint, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base

if TYPE_CHECKING:
    from app.models.member.member import Member


class MemberDevice(Base):
    """푸시를 보낼 기기 하나.

    토큰은 회원이 아니라 **기기**에 붙는다 — 같은 폰에 다른 계정으로 로그인하면
    행이 하나 더 생기는 게 아니라 그 행의 주인이 바뀐다. 그래서 유니크는
    `fcm_token` 단독이다.
    """

    __tablename__ = "member_device"
    __table_args__ = (UniqueConstraint("fcm_token", name="uq_member_device_fcm_token"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    member_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("member.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    fcm_token: Mapped[str] = mapped_column(String(512), nullable=False)
    device_type: Mapped[Optional[str]] = mapped_column(String(50))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    #: 앱이 마지막으로 "이 토큰 살아 있다"고 알려 온 시각. 오래된 기기 정리 기준.
    last_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    #: 이 기기가 AlarmKit 기기 알람으로 울리는 모닝콜 `{schedule_id(str): revision}`.
    #: NULL 이면 기기 알람을 쓰지 않는 기기다(Android·알람 권한 거부·구버전 앱) — 지금처럼
    #: 소리 푸시를 받는다. 값이 있는 예약·버전의 회차만 소리 없이 보낸다. 주인이 바뀌면 비운다.
    morning_call_alarms: Mapped[Optional[dict[str, int]]] = mapped_column(
        JSON(none_as_null=True).with_variant(JSONB(none_as_null=True), "postgresql")
    )

    member: Mapped["Member"] = relationship(back_populates="devices")
