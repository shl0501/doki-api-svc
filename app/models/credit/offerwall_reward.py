from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import JSON, BigInteger, DateTime, ForeignKey, Integer, String, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.sql import func

from app.db.base import Base


class OfferwallReward(Base):
    """오퍼월(무료 충전소) 포스트백 한 건의 지급(2026-11-06, 마이그레이션 183, `services.credit.offerwall`).

    `(provider, transaction_id)` 유일 제약이 같은 거래를 두 번 지급하는 것을 막는다 — 오퍼월은
    응답을 못 받으면 같은 포스트백을 다시 보낸다. 지급 원장(`credit_history`)은 이 행의 id 를
    `reference_id` 로 가리킨다(`reference_type` `offerwall`).

    출석·피드백 보상처럼 회원과 함께 지운다(`ondelete="CASCADE"`). 지급 사실은 원장이 당사자
    기준으로 남긴다(ADR-0034).
    """

    __tablename__ = "offerwall_reward"
    __table_args__ = (
        UniqueConstraint("provider", "transaction_id", name="uq_offerwall_reward_provider_txn"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    #: `app_config.offerwall.providers` 의 공급자 키(예: pincrux).
    provider: Mapped[str] = mapped_column(String(32), nullable=False)
    #: 공급자가 보낸 거래 식별자. 공급자 안에서만 유일하다.
    transaction_id: Mapped[str] = mapped_column(String(255), nullable=False)
    member_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("member.id", ondelete="CASCADE"), nullable=False, index=True
    )
    #: 이번에 준 무상 크레딧.
    credits: Mapped[int] = mapped_column(Integer, nullable=False)
    #: 받은 파라미터 그대로(쿼리·본문을 합친 것). 공급자와 대사할 때 본다.
    payload: Mapped[dict[str, Any]] = mapped_column(
        JSON().with_variant(JSONB, "postgresql"), nullable=False, default=dict
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
