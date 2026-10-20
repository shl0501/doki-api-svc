from __future__ import annotations

from datetime import date, datetime

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Integer,
    SmallInteger,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.sql import func

from app.db.base import Base


class MemberAttendance(Base):
    """MY 탭 출석 한 번(2026-10-21, 마이그레이션 147, `services.credit.attendance`).

    하루(한국 날짜)에 한 줄이다. `(member_id, attend_date)` 유일 제약이 같은 날 두 번 받는 것을
    막고, 원장의 `attendance:{날짜}` 키가 지급을 한 번으로 묶는다. `day_index` 는 7일 보상표의
    몇 번째 칸인지(1..7) — 어제 줄이 있고 그 칸이 7 미만이면 +1, 아니면 1 이다.
    """

    __tablename__ = "member_attendance"
    __table_args__ = (
        UniqueConstraint("member_id", "attend_date", name="uq_member_attendance_day"),
        CheckConstraint("day_index BETWEEN 1 AND 7", name="ck_member_attendance_day_index"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    member_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("member.id", ondelete="CASCADE"), nullable=False, index=True
    )
    #: 한국(KST) 날짜. 하루 경계는 한국 자정이다.
    attend_date: Mapped[date] = mapped_column(Date, nullable=False)
    day_index: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    #: 이날 준 무상 크레딧. 보상표가 나중에 바뀌어도 그때 준 값이 남는다.
    granted: Mapped[int] = mapped_column(Integer, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
