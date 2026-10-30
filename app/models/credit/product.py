from __future__ import annotations

from datetime import datetime, timezone
from typing import Optional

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


PURCHASE_COMPLETED = "COMPLETED"
PURCHASE_REFUNDED = "REFUNDED"


class Product(Base):
    """판매 단위. 콘텐츠 행의 표시 가격과 실제 차감 가격을 분리한다."""

    __tablename__ = "product"
    __table_args__ = (
        CheckConstraint("credit_price > 0", name="ck_product_credit_price"),
        CheckConstraint("price_version > 0", name="ck_product_price_version"),
        CheckConstraint(
            "available_to IS NULL OR available_from IS NULL OR available_to > available_from",
            name="ck_product_sale_window",
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    code: Mapped[str] = mapped_column(String(100), nullable=False, unique=True)
    product_type: Mapped[str] = mapped_column(
        String(30), nullable=False, default="shorts", server_default="shorts"
    )
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    credit_price: Mapped[int] = mapped_column(Integer, nullable=False)
    price_version: Mapped[int] = mapped_column(
        Integer, nullable=False, default=1, server_default="1"
    )
    is_active: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=text("true")
    )
    available_from: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    available_to: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )


class ProductShorts(Base):
    """상품과 해금될 쇼츠의 연결. 한 상품이 여러 편을 묶을 수 있다."""

    __tablename__ = "product_shorts"
    __table_args__ = (
        UniqueConstraint("product_id", "shorts_id", name="uq_product_shorts_pair"),
        Index(
            "uq_product_shorts_primary_offer",
            "shorts_id",
            unique=True,
            postgresql_where=text("is_primary_offer"),
            sqlite_where=text("is_primary_offer = 1"),
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    product_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("product.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    shorts_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("shorts.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    is_primary_offer: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=text("true")
    )


class MemberProductPurchase(Base):
    """크레딧으로 산 상품. 가격은 반드시 구매 시점 스냅샷으로 보존한다."""

    __tablename__ = "member_product_purchase"
    __table_args__ = (
        UniqueConstraint(
            "party_id", "idempotency_key", name="uq_purchase_member_idempotency"
        ),
        Index("ix_purchase_member_product_status", "party_id", "product_id", "status"),
        CheckConstraint(
            "status IN ('COMPLETED','REFUNDED')", name="ck_member_product_purchase_status"
        ),
        CheckConstraint("credit_price > 0", name="ck_purchase_credit_price"),
        CheckConstraint("price_version > 0", name="ck_purchase_price_version"),
        CheckConstraint(
            "spent_paid_credit >= 0 AND spent_free_credit >= 0",
            name="ck_purchase_spent_credit",
        ),
        CheckConstraint(
            "spent_paid_credit + spent_free_credit = credit_price",
            name="ck_purchase_spent_matches_price",
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    #: 거래 당사자(`models.member.party`). 탈퇴해도 이 기록은 당사자에 남는다.
    party_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("party.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    product_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("product.id"), nullable=False, index=True
    )
    credit_history_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("credit_history.id"), nullable=False, unique=True
    )
    idempotency_key: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
        default=PURCHASE_COMPLETED,
        server_default=PURCHASE_COMPLETED,
    )
    product_code: Mapped[str] = mapped_column(String(100), nullable=False)
    product_name: Mapped[str] = mapped_column(String(200), nullable=False)
    credit_price: Mapped[int] = mapped_column(Integer, nullable=False)
    price_version: Mapped[int] = mapped_column(Integer, nullable=False)
    spent_paid_credit: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    spent_free_credit: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    purchased_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(),
        default=lambda: datetime.now(timezone.utc),
    )
    refunded_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))


class MemberShortsEntitlement(Base):
    """회원에게 실제 원본 URL을 열어 주는 서버 권한."""

    __tablename__ = "member_shorts_entitlement"
    __table_args__ = (
        UniqueConstraint("party_id", "shorts_id", name="uq_member_shorts_entitlement"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    #: 거래 당사자(`models.member.party`). 탈퇴해도 이 기록은 당사자에 남는다.
    party_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("party.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    shorts_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("shorts.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    purchase_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("member_product_purchase.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    granted_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    revoked_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
