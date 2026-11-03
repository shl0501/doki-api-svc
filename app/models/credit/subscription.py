"""구독 거래는 탈퇴 후에도 party에 남는다. 일별 사용량은 별도 이용권 표에 둔다."""
from datetime import datetime

from sqlalchemy import BigInteger, Boolean, CheckConstraint, DateTime, ForeignKey, Integer, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class SubscriptionPlan(Base):
    __tablename__ = "subscription_plan"
    __table_args__ = (
        CheckConstraint("daily_messages > 0 AND daily_messages <= 1000", name="ck_subscription_messages"),
        CheckConstraint("daily_seconds > 0 AND daily_seconds <= 86400", name="ck_subscription_seconds"),
    )
    product_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    title: Mapped[str] = mapped_column(String(100), nullable=False)
    base_plan_id: Mapped[str] = mapped_column(String(64), nullable=False)
    daily_messages: Mapped[int] = mapped_column(Integer, nullable=False)
    daily_seconds: Mapped[int] = mapped_column(Integer, nullable=False)
    credit_package_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("credit_package.id"), nullable=False)
    sales_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default="false")


class GoogleSubscription(Base):
    __tablename__ = "google_subscription"
    token_key: Mapped[str] = mapped_column(String(64), primary_key=True)
    party_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("party.id", ondelete="CASCADE"), nullable=False, index=True)
    purchase_token: Mapped[str] = mapped_column(Text, nullable=False)
    product_id: Mapped[str] = mapped_column(String(64), ForeignKey("subscription_plan.product_id"), nullable=False)
    state: Mapped[str] = mapped_column(String(64), nullable=False)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    checked_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, index=True)
    latest_order_key: Mapped[str | None] = mapped_column(String(64))
    auto_renewing: Mapped[bool] = mapped_column(Boolean, nullable=False)
    superseded: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default="false")
    acknowledged: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default="false")


class SubscriptionAccount(Base):
    __tablename__ = "subscription_account"
    party_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("party.id", ondelete="CASCADE"), primary_key=True)
    account_id: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())


class SubscriptionPeriod(Base):
    __tablename__ = "subscription_period"
    order_key: Mapped[str] = mapped_column(String(64), primary_key=True)
    token_key: Mapped[str] = mapped_column(String(64), ForeignKey("google_subscription.token_key", ondelete="CASCADE"), nullable=False, index=True)
    payment_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("payment.id", ondelete="CASCADE"), nullable=False, unique=True)
    daily_messages: Mapped[int] = mapped_column(Integer, nullable=False)
    daily_seconds: Mapped[int] = mapped_column(Integer, nullable=False)


class SubscriptionVoidedOrder(Base):
    __tablename__ = "subscription_voided_order"
    # 지급보다 환불 알림이 먼저 와도 해당 갱신 주문의 재지급을 막는다.
    order_key: Mapped[str] = mapped_column(String(64), primary_key=True)
    token_key: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())


class SubscriptionTermsAcceptance(Base):
    __tablename__ = "subscription_terms_acceptance"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    party_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("party.id", ondelete="CASCADE"), nullable=False, index=True)
    product_id: Mapped[str] = mapped_column(String(64), ForeignKey("subscription_plan.product_id"), nullable=False)
    terms_document_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("terms_document.id"), nullable=False)
    accepted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
