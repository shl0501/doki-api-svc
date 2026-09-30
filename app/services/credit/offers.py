"""특가 창 전용 상품의 판매 조건.

특가 상품은 `credit_package.offer_code` 로 창 하나에 묶인다. 창이 닫혀 있으면 목록에도
나오지 않고 결제 준비도 거절한다 — 화면에서 감추는 것만으로는 주문번호를 아는 사람을
막지 못한다.
"""

from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncSession

from app.models.credit.credit_package import CreditPackage
from app.services import app_settings

#: 앱 사전신청을 마친 사람에게 한 번 보여 주는 창.
OFFER_PREREGISTER = "preregister"

_SWITCH_BY_OFFER = {
    OFFER_PREREGISTER: app_settings.PREREGISTER_OFFER_ENABLED,
}


def is_known_offer(offer_code: str) -> bool:
    return offer_code in _SWITCH_BY_OFFER


async def is_offer_open(
    db: AsyncSession, offer_code: str, *, in_transaction: bool = False
) -> bool:
    """창이 열려 있는가. 모르는 이름은 닫힌 것으로 본다.

    돈이 움직이는 자리는 `in_transaction=True` 로 부른다 — 방금 끈 창으로 결제가
    준비되면 안 된다.
    """
    setting = _SWITCH_BY_OFFER.get(offer_code)
    if setting is None:
        return False
    if in_transaction:
        return await app_settings.read_in_transaction(db, setting)
    return await app_settings.get(db, setting)


async def is_package_on_sale(db: AsyncSession, package: CreditPackage) -> bool:
    """상시 상품은 언제나 판다. 특가 상품은 그 창이 열려 있을 때만 판다."""
    if package.offer_code is None:
        return True
    return await is_offer_open(db, package.offer_code, in_transaction=True)
