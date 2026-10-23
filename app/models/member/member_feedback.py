from __future__ import annotations

from datetime import datetime

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Integer,
    SmallInteger,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.sql import func

from app.db.base import Base


class MemberFeedback(Base):
    """앱 안 피드백 한 번(2026-10-23, 마이그레이션 151, `services.credit.feedback`).

    회원마다 한 줄이다. `member_id` 유일 제약이 두 번 받는 것을 막고, 원장의 `feedback:reward` 키가
    지급을 한 번으로 묶는다. 스토어 리뷰와는 무관하다 — 스토어 리뷰에 보상을 거는 것은 Google Play·
    App Store 정책 위반이라, 보상은 이 앱 안 피드백에만 준다.
    """

    __tablename__ = "member_feedback"
    __table_args__ = (
        UniqueConstraint("member_id", name="uq_member_feedback_member"),
        CheckConstraint("rating BETWEEN 1 AND 5", name="ck_member_feedback_rating"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    member_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("member.id", ondelete="CASCADE"), nullable=False
    )
    rating: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    comment: Mapped[str | None] = mapped_column(Text, nullable=True)
    #: android · ios · web. 앱이 보낸 값(모르면 비운다).
    platform: Mapped[str | None] = mapped_column(String(16), nullable=True)
    locale: Mapped[str | None] = mapped_column(String(16), nullable=True)
    #: 이때 준 무상 크레딧. 설정이 나중에 바뀌어도 그때 준 값이 남는다.
    granted: Mapped[int] = mapped_column(Integer, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class MemberFeedbackPrompt(Base):
    """앱 안 피드백 창을 닫은 기록(2026-10-24, 마이그레이션 152, `services.credit.feedback`).

    회원마다 한 줄. 닫으면 `dismissed` 가 하나 늘고 `last_dismissed_at` 이 바뀐다. 서버는
    `promo.feedback.retry_days` 가 지나야 다시 묻고, `promo.feedback.max_asks` 번 닫았으면 더 묻지
    않는다. 냈으면(`member_feedback` 행) 이 표와 무관하게 끝이다.
    """

    __tablename__ = "member_feedback_prompt"

    member_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("member.id", ondelete="CASCADE"), primary_key=True
    )
    dismissed: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    last_dismissed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
