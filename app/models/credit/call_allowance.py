"""구독의 통화 시간은 credit lot과 별도다. 지급은 검증된 결제 처리기만 담당한다."""
from datetime import date, datetime
from uuid import uuid4

from sqlalchemy import BigInteger, Boolean, CheckConstraint, Date, DateTime, ForeignKey, Index, Integer, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class MemberCallAllowance(Base):
    __tablename__ = "member_call_allowance"
    __table_args__ = (
        CheckConstraint("daily_seconds > 0 AND daily_seconds <= 86400", name="ck_call_allowance_daily_seconds"),
        CheckConstraint("valid_until > valid_from", name="ck_call_allowance_period"),
    )
    member_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("member.id", ondelete="CASCADE"), primary_key=True)
    plan_code: Mapped[str] = mapped_column(String(64), nullable=False)
    # 스토어 검증 후 적용한 결제 기간의 식별자. 공개 요청으로 만들지 않는다.
    period_reference: Mapped[str] = mapped_column(String(255), nullable=False, unique=True)
    daily_seconds: Mapped[int] = mapped_column(Integer, nullable=False)
    daily_messages: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    valid_from: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    valid_until: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class CallAllowanceDebit(Base):
    __tablename__ = "call_allowance_debit"
    __table_args__ = (
        UniqueConstraint("call_id", "reserved_from", name="uq_call_allowance_slot"),
        CheckConstraint("seconds > 0 AND seconds <= 60", name="ck_call_allowance_debit_seconds"),
        Index("ix_call_allowance_member_day", "member_id", "usage_day"),
    )
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    member_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("member.id", ondelete="CASCADE"), nullable=False)
    # 통화 로그가 정리돼도 하루 사용량은 없어지지 않는다.
    call_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("video_chatting.id", ondelete="SET NULL"), index=True)
    period_reference: Mapped[str] = mapped_column(String(255), nullable=False)
    usage_day: Mapped[date] = mapped_column(Date, nullable=False)
    seconds: Mapped[int] = mapped_column(Integer, nullable=False)
    reserved_from: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    reserved_until: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class CallCreditConsent(Base):
    __tablename__ = "call_credit_consent"
    __table_args__ = (CheckConstraint("per_minute > 0", name="ck_call_consent_price"),)
    call_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("video_chatting.id", ondelete="CASCADE"), primary_key=True)
    per_minute: Mapped[int] = mapped_column(Integer, nullable=False)
    accepted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class MessageAllowanceDebit(Base):
    __tablename__ = "message_allowance_debit"
    __table_args__ = (Index("ix_message_allowance_member_day", "member_id", "usage_day"),)
    key: Mapped[str] = mapped_column(String(100), primary_key=True)
    member_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("member.id", ondelete="CASCADE"), nullable=False)
    usage_day: Mapped[date] = mapped_column(Date, nullable=False)
    refunded: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
