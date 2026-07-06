from __future__ import annotations

from typing import TYPE_CHECKING, Optional

from sqlalchemy import BigInteger, ForeignKey, String
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base

if TYPE_CHECKING:
    from app.models.member.member import Member


class MemberDevice(Base):
    __tablename__ = "member_device"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    member_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("member.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    fcm_token: Mapped[Optional[str]] = mapped_column(String(512))
    device_type: Mapped[Optional[str]] = mapped_column(String(50))

    member: Mapped["Member"] = relationship(back_populates="devices")
