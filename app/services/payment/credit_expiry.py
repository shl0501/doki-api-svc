"""결제로 산 크레딧의 만료 설정 — 결제를 열 때와 적립할 때 같은 함수로 읽는다.

결제로 산 크레딧은 적립하는 순간 `credit.paid_expire_months`·`credit.bonus_expire_days`
로 기한을 박는다(`credit-commerce.md` Credit Expiry Lifecycle). 행이 없거나 값이 틀리면
적립할 수 없다. 코드가 대신 기한을 정하지 않는다(ADR-0026 「코드 기본값을 두지 않는다」).

그래서 그 값에 기대는 일만 닫는다.

- 주문을 열 때(`prepare.create_prepare_order`, `billing._open_charge`) 미리 읽고, 못 읽으면
  주문을 만들지 않는다. 돈이 움직이기 전에 거절한다.
- 확정할 때(`complete.confirm_paid`, 구글 `iap.grant.grant_store_purchase`)도 같은 함수로
  읽는다. 주문을 연 뒤 행이 사라졌으면 PG 결제는 보상 취소로 되돌리고, 구글 구매는
  지급하지 않는다(소비되지 않은 구매는 설정이 돌아온 뒤 재전송으로 지급된다).

어느 쪽이든 응답은 503 `CREDIT_GRANT_UNAVAILABLE` 이고 원인은 error 로그로 남긴다.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass

from sqlalchemy.ext.asyncio import AsyncSession

from app.errors import Unavailable
from app.services import app_settings

logger = logging.getLogger(__name__)

CREDIT_GRANT_UNAVAILABLE = "CREDIT_GRANT_UNAVAILABLE"


class CreditGrantUnavailable(Unavailable):
    """만료 설정을 읽지 못해 결제로 산 크레딧을 적립할 수 없다. 503 `{code, message}`."""

    code = CREDIT_GRANT_UNAVAILABLE
    detail_form = "object"

    def __init__(self, message: str = "지금은 결제할 수 없습니다. 잠시 뒤 다시 시도해 주세요."):
        super().__init__(message)


@dataclass(frozen=True)
class PurchaseExpiry:
    """적립할 때 lot 에 박을 기한. 0 이면 만료 없음."""

    bonus_days: int
    paid_months: int


async def read_purchase_expiry(db: AsyncSession) -> PurchaseExpiry:
    """지금 트랜잭션에서 두 설정을 읽는다. 못 읽으면 `CreditGrantUnavailable`."""
    try:
        return PurchaseExpiry(
            bonus_days=await app_settings.read_in_transaction(
                db, app_settings.CREDIT_BONUS_EXPIRE_DAYS
            ),
            paid_months=await app_settings.read_in_transaction(
                db, app_settings.CREDIT_PAID_EXPIRE_MONTHS
            ),
        )
    except app_settings.AppSettingError as exc:
        logger.error("credit expiry settings are unavailable; purchases are closed: %s", exc)
        raise CreditGrantUnavailable() from exc
