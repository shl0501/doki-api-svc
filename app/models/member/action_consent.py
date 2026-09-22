from __future__ import annotations

from datetime import datetime

from sqlalchemy import (
    JSON,
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    String,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class ActionConsent(Base):
    """결제·본인확인 직전에 사용자가 확인한 문서 버전의 append-only 증빙."""

    __tablename__ = "action_consent"
    __table_args__ = (
        UniqueConstraint(
            "member_id", "action", "request_id", name="uq_action_consent_request"
        ),
        CheckConstraint(
            "action IN ('payment', 'subscription', 'identity_verification')",
            name="ck_action_consent_action",
        ),
        CheckConstraint(
            "source IN ('ios', 'android', 'web')", name="ck_action_consent_source"
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    member_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("member.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    action: Mapped[str] = mapped_column(String(32), nullable=False)
    request_id: Mapped[str] = mapped_column(String(255), nullable=False)
    document_versions: Mapped[dict[str, int]] = mapped_column(JSON, nullable=False)
    locale: Mapped[str] = mapped_column(
        String(20), nullable=False, default="ko-KR", server_default="ko-KR"
    )
    jurisdiction: Mapped[str] = mapped_column(
        String(16), nullable=False, default="KR", server_default="KR"
    )
    source: Mapped[str] = mapped_column(String(16), nullable=False)
    occurred_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), index=True
    )
