from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING, Optional

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Integer,
    String,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base

if TYPE_CHECKING:
    from app.models.member.member import Member


class MemberConsent(Base):
    """회원의 현재 동의 상태. 변경 증빙은 MemberConsentHistory에 누적한다."""

    __tablename__ = "member_consent"
    __table_args__ = (
        UniqueConstraint("member_id", name="uq_member_consent_member_id"),
        CheckConstraint(
            "terms_version IS NULL OR terms_version > 0",
            name="ck_member_consent_terms_version_positive",
        ),
        CheckConstraint(
            "last_source IN ('ios', 'android', 'web')", name="ck_member_consent_source"
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    member_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("member.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    terms_version: Mapped[Optional[int]] = mapped_column(Integer)
    terms_locale: Mapped[Optional[str]] = mapped_column(String(20))
    terms_jurisdiction: Mapped[Optional[str]] = mapped_column(String(16))
    required_terms_agreed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    marketing_opt_in: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )
    marketing_updated_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    last_source: Mapped[str] = mapped_column(String(16), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    member: Mapped["Member"] = relationship(back_populates="consent")


class MemberConsentHistory(Base):
    """동의·철회 감사 이력. 현재 상태를 바꿀 때 append-only로 한 행씩 쌓는다."""

    __tablename__ = "member_consent_history"
    __table_args__ = (
        CheckConstraint(
            "event_type IN ('terms_accepted', 'marketing_opted_in', 'marketing_opted_out')",
            name="ck_member_consent_history_event_type",
        ),
        CheckConstraint(
            "terms_version IS NULL OR terms_version > 0",
            name="ck_member_consent_history_terms_version_positive",
        ),
        CheckConstraint(
            "source IN ('ios', 'android', 'web')",
            name="ck_member_consent_history_source",
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    member_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("member.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    event_type: Mapped[str] = mapped_column(String(32), nullable=False)
    terms_version: Mapped[Optional[int]] = mapped_column(Integer)
    terms_locale: Mapped[Optional[str]] = mapped_column(String(20))
    terms_jurisdiction: Mapped[Optional[str]] = mapped_column(String(16))
    marketing_opt_in: Mapped[bool] = mapped_column(Boolean, nullable=False)
    source: Mapped[str] = mapped_column(String(16), nullable=False)
    occurred_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), index=True
    )

    member: Mapped["Member"] = relationship(back_populates="consent_history")
