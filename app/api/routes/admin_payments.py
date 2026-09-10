"""관리자 강제 취소 창구.

## 왜 따로 있는가

회원용 취소(`POST /api/v1/payments/{order_id}/cancel`)에는 가드가 둘 있다.

    본인 것만                    남의 주문을 취소하지 못하게
    적립된 크레딧이 온전할 때만   300개를 사서 다 쓰고 환불받는 길을 막으려고

둘 다 옳다. 그런데 그 바깥의 일이 실제로 생긴다.

    웹훅이 유실돼 크레딧이 안 들어간 결제
    고객센터로 들어온 환불 요구
    카드사 이의제기

지금까지 이런 상황의 유일한 수단은 **DB 를 직접 만지는 것**이었고, 그러면 환불이
포트원에 걸리지도 않고 기록도 남지 않는다. 창구를 여는 이유는 권한을 넓히려는 것이
아니라 **그 일이 흔적을 남기게 하려는 것**이다.

## 열쇠

`ADMIN_API_TOKEN` 헤더 하나다. 관리자 계정 체계가 아직 없어 공유 토큰으로 대신한다.
그래서 두 가지를 둔다.

    비어 있으면 401     설정을 안 했을 때 열려 있는 사고를 막는다
    actor 를 필수로     토큰이 신원을 말해 주지 않으므로 호출자가 적는다

`actor` 는 증명이 아니라 실마리다. 공유 토큰인 이상 서버가 검증할 방법이 없고,
그 한계를 감춘 채 "관리자 id" 라고 부르지 않는다.

## 하지 않는 것

크레딧 잔액을 보지 않는다. 이미 쓴 크레딧이 있으면 회수는 잔액 0 에서 멈추고
차액은 회사 손실로 남는다(`cancel_payment` 가 경고를 찍는다). **그 판단을 하라고
사람을 부른 것**이므로 여기서 다시 막지 않는다.
"""

from __future__ import annotations

import hmac
import logging

from fastapi import APIRouter, Depends, Header, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.routes.payments import _payment_response, get_portone_client
from app.api.schemas.payment import AdminCancelPaymentRequest, PaymentResponse
from app.config import Settings, get_settings
from app.db.session import get_db
from app.services.payment import cancel_payment, get_order
from app.services.payment.complete import PaymentConflict
from app.services.payment.portone.client import PortOneClient
from app.services.payment.portone.errors import PortOneApiError, PortOneTransportError

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1/admin/payments", tags=["admin"])


def require_admin_token(
    x_admin_token: str | None = Header(default=None, alias="X-Admin-Token"),
) -> None:
    """설정이 없으면 닫는다 — 빈 토큰과 빈 헤더가 우연히 같아지면 안 된다."""
    expected = (get_settings().admin_api_token or "").strip()
    if not expected or x_admin_token is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail="관리자 토큰이 필요합니다."
        )
    if not hmac.compare_digest(x_admin_token.strip(), expected):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail="관리자 토큰이 필요합니다."
        )


@router.post(
    "/{order_id}/cancel",
    response_model=PaymentResponse,
    dependencies=[Depends(require_admin_token)],
)
async def force_cancel(
    order_id: str,
    body: AdminCancelPaymentRequest,
    db: AsyncSession = Depends(get_db),
    client: PortOneClient = Depends(get_portone_client),
    settings: Settings = Depends(get_settings),
):
    """어떤 결제든 취소한다. 크레딧을 이미 썼어도 막지 않는다.

    회원 창구와 다른 점은 셋뿐이다 — 소유자를 보지 않고, 잔액을 보지 않고,
    누가 했는지를 `payment.cancelled_by` 에 남긴다.
    """
    payment = await get_order(db, order_id)
    if payment is None:
        raise HTTPException(status_code=404, detail="결제 내역을 찾을 수 없습니다.")

    logger.warning(
        "admin force-cancel requested order=%s member=%s actor=%s reason=%s",
        order_id,
        payment.member_id,
        body.actor,
        body.reason,
    )

    try:
        payment = await cancel_payment(
            db,
            client,
            settings,
            payment=payment,
            reason=body.reason,
            cancel_amount=body.cancel_amount,
            actor=body.actor,
        )
    except PaymentConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    except PortOneApiError as exc:
        raise HTTPException(status_code=400, detail=exc.message or "취소에 실패했습니다.")
    except PortOneTransportError:
        raise HTTPException(status_code=502, detail="결제사와 통신하지 못했습니다.")

    # 회원 창구와 같은 모양으로 답한다. 조립을 베끼면 한쪽만 고쳐져 갈린다.
    return _payment_response(payment)
