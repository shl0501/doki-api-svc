"""반복 예약과 회차 원장. 기기별 발송·lease는 outbox_event가 소유한다."""

from datetime import datetime

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class MorningCallSchedule(Base):
    __tablename__ = "morning_call_schedule"
    __table_args__ = (
        UniqueConstraint(
            "member_id", "character_id", name="uq_morning_call_schedule_pair"
        ),
        CheckConstraint(
            "minute_of_day BETWEEN 0 AND 1439", name="ck_morning_call_time"
        ),
        CheckConstraint(
            "weekdays_mask BETWEEN 1 AND 127", name="ck_morning_call_weekdays"
        ),
        CheckConstraint("revision > 0", name="ck_morning_call_revision"),
        CheckConstraint(
            "NOT enabled OR next_fire_at IS NOT NULL", name="ck_morning_call_next"
        ),
        Index(
            "ix_morning_call_due",
            "next_fire_at",
            "id",
            postgresql_where=text("enabled"),
        ),
    )
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    member_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("member.id", ondelete="CASCADE")
    )
    character_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("character.id", ondelete="CASCADE")
    )
    minute_of_day: Mapped[int] = mapped_column(Integer)
    timezone: Mapped[str] = mapped_column(String(64))
    weekdays_mask: Mapped[int] = mapped_column(Integer)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    revision: Mapped[int] = mapped_column(Integer, default=1)
    next_fire_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class MorningCallOccurrence(Base):
    __tablename__ = "morning_call_occurrence"
    __table_args__ = (
        UniqueConstraint(
            "schedule_id", "scheduled_at", name="uq_morning_call_occurrence"
        ),
        CheckConstraint(
            "status IN ('pending','accepted','declined','cancelled','expired','no_devices')",
            name="ck_morning_call_occurrence_status",
        ),
        CheckConstraint("expires_at > scheduled_at", name="ck_morning_call_expiration"),
        Index("ix_morning_call_expiry", "status", "expires_at", "id"),
    )
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    schedule_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("morning_call_schedule.id", ondelete="CASCADE"),
        index=True,
    )
    schedule_revision: Mapped[int] = mapped_column(Integer)
    scheduled_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    status: Mapped[str] = mapped_column(String(20), default="pending")
    call_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("video_chatting.id", ondelete="SET NULL")
    )
    accepted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    received_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    resumed: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
