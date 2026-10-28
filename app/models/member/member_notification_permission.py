from __future__ import annotations

from datetime import datetime

from sqlalchemy import BigInteger, DateTime, ForeignKey, String, func
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class MemberNotificationPermission(Base):
    """Last OS notification setting reported by one app installation.

    This is independent of the FCM token: Android can obtain a token even when
    notifications are blocked, and a permitted device can temporarily lack one.
    """

    __tablename__ = "member_notification_permission"

    installation_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    member_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("member.id", ondelete="CASCADE"), nullable=False, index=True
    )
    platform: Mapped[str] = mapped_column(String(10), nullable=False)
    permission_status: Mapped[str] = mapped_column(String(20), nullable=False)
    first_reported_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    last_reported_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), index=True
    )
