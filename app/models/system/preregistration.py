from __future__ import annotations

from datetime import datetime
from typing import Optional

from sqlalchemy import (
    BigInteger,
    Boolean,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    false,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class Preregistration(Base):
    """앱 출시 알림 사전신청.

    연락처는 신청자가 적은 글 그대로 둔다. 알림을 보낼 때 사람이 읽고 판단한다.
    휴대폰 번호로 보이면 숫자만 따로 `contact_phone` 에 둔다 — 보너스는 그 번호로 본인인증한
    사람에게 준다. 번호만 적으면 받을 수 있게 하면 남의 번호를 적어 남의 보너스를 가져간다.
    """

    __tablename__ = "app_preregistration"
    __table_args__ = (
        # 보너스는 회원 한 명에게 한 번만 준다. 연락처를 여러 개 적어도 두 번 받지 못한다.
        Index("uq_app_preregistration_bonus_member", "bonus_member_id", unique=True),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    contact: Mapped[str] = mapped_column(String(200), index=True)
    #: 로그인한 채 신청했을 때만 남는다. 회원이 탈퇴해도 신청 기록은 남긴다.
    member_id: Mapped[Optional[int]] = mapped_column(
        BigInteger, ForeignKey("member.id", ondelete="SET NULL")
    )
    source: Mapped[str] = mapped_column(String(40))
    locale: Mapped[Optional[str]] = mapped_column(String(10))
    privacy_agreed: Mapped[bool] = mapped_column(Boolean)
    #: 출시 알림은 광고성 정보다. 동의하지 않은 연락처로는 보내지 않는다.
    marketing_agreed: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=false()
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    #: 연락처가 휴대폰 번호면 숫자만 남긴 값. 나중에 그 번호로 본인인증한 회원에게 보너스를
    #: 준다. 번호가 아니면 비어 있고 보너스도 없다.
    contact_phone: Mapped[Optional[str]] = mapped_column(String(20), index=True)
    #: 실제로 지급한 크레딧. 지급 전에는 비어 있다. 약속한 수량은 운영 설정이 갖는다.
    bonus_credits: Mapped[Optional[int]] = mapped_column(Integer)
    bonus_member_id: Mapped[Optional[int]] = mapped_column(
        BigInteger, ForeignKey("member.id", ondelete="SET NULL")
    )
    bonus_granted_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
