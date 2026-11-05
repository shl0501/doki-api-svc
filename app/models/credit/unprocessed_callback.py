from __future__ import annotations

from datetime import datetime
from typing import Optional

from sqlalchemy import BigInteger, DateTime, String, Text, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class UnprocessedCallback(Base):
    """외부 콜백(포트원 웹훅·애플 알림·구글 RTDN) 중 「처리 못 한 알림」.

    인증은 통과했지만 다시 받아도 결과가 같은 실패(모르는 주문·금액 불일치·등록 안 된
    상품·계정 불일치 등)는 이 행으로 남기고 2xx 로 받는다 — 4xx 로 돌려보내면 보낸 쪽이
    끝없이 재전송한다. 다시 받으면 결과가 달라질 수 있는 실패(설정 없음·DB 오류·외부 조회
    실패)는 이 행을 남기지 않고 5xx 로 돌려 재전송을 받는다(ADR-0035 X10).

    사람이 원인을 고치고 처리했으면 `resolved_at` 을 채운다.

        source       portone | apple | google_rtdn
        external_id  보낸 쪽의 알림 식별자(포트원 transactionId·애플 notificationUUID·
                     Pub/Sub messageId). 같은 알림·같은 실패는 한 행이다.
        event_type   알림 종류(Transaction.Paid·REFUND·subscriptionNotification 등)
        error_code   실패한 `DomainError.code`
        reason       실패 문장(로그와 같은 것)
        payload      받은 본문 원문
    """

    __tablename__ = "unprocessed_callback"
    __table_args__ = (
        UniqueConstraint(
            "source", "external_id", "error_code", name="uq_unprocessed_callback_source_external_code"
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    source: Mapped[str] = mapped_column(String(20), nullable=False)
    external_id: Mapped[str] = mapped_column(String(255), nullable=False)
    event_type: Mapped[Optional[str]] = mapped_column(String(100))
    error_code: Mapped[str] = mapped_column(String(64), nullable=False)
    reason: Mapped[Optional[str]] = mapped_column(Text)
    payload: Mapped[Optional[str]] = mapped_column(Text)
    received_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    resolved_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
