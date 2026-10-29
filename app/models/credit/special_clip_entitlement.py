from __future__ import annotations

from datetime import datetime, timezone
from typing import Optional

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.sql import func

from app.db.base import Base


class MemberSpecialClipEntitlement(Base):
    """회원이 크레딧으로 영구 해금한 특별행동 영상.

    신규 ``character_clip``과 레거시 ``character_action``이 공존하므로 FK 두 개 중
    정확히 하나만 채운다. 이 행은 구매 당시 가격 snapshot과 원장 연결을 함께 보존한다.

    웹 무료로 연 행(`services.web_free`)은 가격이 0 이고 원장 연결이 없다(`credit_history_id`
    NULL, 마이그레이션 124). 돈이 움직이지 않았으니 가리킬 거래가 없다.
    """

    __tablename__ = "member_special_clip_entitlement"
    __table_args__ = (
        CheckConstraint(
            "(character_clip_id IS NOT NULL AND character_action_id IS NULL) OR "
            "(character_clip_id IS NULL AND character_action_id IS NOT NULL)",
            name="ck_special_clip_entitlement_one_asset",
        ),
        CheckConstraint(
            "credit_price >= 0", name="ck_special_clip_entitlement_price"
        ),
        CheckConstraint(
            "spent_paid_credit >= 0 AND spent_free_credit >= 0",
            name="ck_special_clip_entitlement_spent_nonnegative",
        ),
        CheckConstraint(
            "spent_paid_credit + spent_free_credit = credit_price",
            name="ck_special_clip_entitlement_spent_matches_price",
        ),
        UniqueConstraint(
            "member_id",
            "idempotency_key",
            name="uq_special_clip_entitlement_member_idempotency",
        ),
        Index(
            "uq_special_clip_entitlement_clip",
            "member_id",
            "character_clip_id",
            unique=True,
            postgresql_where=text("character_clip_id IS NOT NULL"),
            sqlite_where=text("character_clip_id IS NOT NULL"),
        ),
        Index(
            "uq_special_clip_entitlement_action",
            "member_id",
            "character_action_id",
            unique=True,
            postgresql_where=text("character_action_id IS NOT NULL"),
            sqlite_where=text("character_action_id IS NOT NULL"),
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    # 탈퇴해도 남기는 거래 기록이다(`services.member.delete`). 회원 끈만 비운다.
    member_id: Mapped[Optional[int]] = mapped_column(
        BigInteger,
        ForeignKey("member.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    character_clip_id: Mapped[Optional[int]] = mapped_column(
        BigInteger,
        ForeignKey("character_clip.id", ondelete="CASCADE"),
        index=True,
    )
    character_action_id: Mapped[Optional[int]] = mapped_column(
        BigInteger,
        ForeignKey("character_action.id", ondelete="CASCADE"),
        index=True,
    )
    credit_history_id: Mapped[Optional[int]] = mapped_column(
        BigInteger,
        ForeignKey("credit_history.id", ondelete="RESTRICT"),
        nullable=True,
        unique=True,
    )
    idempotency_key: Mapped[str] = mapped_column(String(64), nullable=False)
    credit_price: Mapped[int] = mapped_column(Integer, nullable=False)
    spent_paid_credit: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    spent_free_credit: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    granted_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        default=lambda: datetime.now(timezone.utc),
    )
