from __future__ import annotations

from datetime import datetime
from typing import Optional

from sqlalchemy import BigInteger, Boolean, DateTime, Index, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class PaymentWebhook(Base):
    """포트원이 보내온 결제 상태 통지의 수신 기록.

    웹훅은 **여러 번 온다**. 관리자콘솔에서 손으로 재전송할 수도 있고, 우리가 2xx 를
    늦게 돌려주면 자동으로 다시 온다. 같은 통지를 두 번 처리하면 크레딧이 두 번
    적립되므로, `(tid, status)` 로 유일 제약을 걸어 두 번째 삽입이 실패하게 만든다 —
    애플리케이션에서 "이미 처리했나" 를 조회로 확인하면 동시에 도착한 두 건이 둘 다
    통과하는 창이 남는다.

    ## 컬럼 이름과 담기는 값이 어긋나 보이는 이유

        tid      포트원 `data.transactionId` (나이스페이 시절 이름이 남았다)
        order_id 포트원 `data.paymentId` — 우리 `payment.order_no` 와 같은 값이다
        status   웹훅 **종류**(`Transaction.Paid` 등). 결제 상태가 아니다

    `status` 에 종류를 담는 것이 유일 제약의 핵심이다. 포트원의 재전송은 같은
    transactionId·종류로 오므로, 자동 재시도와 손으로 누른 재전송이 함께 걸린다.
    헤더의 `webhook-id` 로 걸면 콘솔 재전송이 새 id 를 받아 빠져나간다.

    본문은 통째로 남긴다. 처리에 실패했을 때 무엇이 왔는지가 유일한 단서다.
    """

    __tablename__ = "payment_webhook"
    __table_args__ = (Index("uq_payment_webhook_tid_status", "tid", "status", unique=True),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    tid: Mapped[str] = mapped_column(String(255), nullable=False)
    order_id: Mapped[Optional[str]] = mapped_column(String(100), index=True)
    status: Mapped[str] = mapped_column(String(50), nullable=False)
    payload: Mapped[Optional[str]] = mapped_column(Text)
    #: 서명 검증을 통과했는지. 실패한 것도 남긴다 — 남의 장난인지 우리 키가 틀린
    #: 것인지는 기록이 있어야 가른다.
    verified: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="0")
    applied: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="0")
    received_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    #: 처리가 끝난 시각(적립·기록·「처리 못 한 알림」 어느 쪽이든). 비어 있으면 앞선 수신이
    #: 5xx 로 끝난 것이다 — 같은 (tid, status) 재전송이 오면 다시 처리한다.
    processed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
