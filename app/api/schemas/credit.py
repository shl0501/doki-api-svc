from datetime import datetime
from typing import Optional

from pydantic import BaseModel


class BalanceResponse(BaseModel):
    balance: int
    paid_credit: int
    free_credit: int


class PackageItem(BaseModel):
    id: int
    credits: int
    price: Optional[int]
    currency: str = "KRW"


class PackageListResponse(BaseModel):
    packages: list[PackageItem]


class PaymentRow(BaseModel):
    id: int
    transaction_type: Optional[str]
    change_amount: Optional[int]
    paid_amount: Optional[int] = None
    free_amount: Optional[int] = None
    created_at: Optional[datetime] = None
    #: 이 내역으로 **들어온** 크레딧의 유효기간. 유상이 섞여 있으면 유상 것을 낸다 —
    #: 돈을 내고 산 쪽의 기한이 사용자가 알아야 하는 날짜다. 기한이 없거나 크레딧이
    #: 나간 내역(사용·만료·회수)이면 `None`.
    expires_at: Optional[datetime] = None
    #: 내역의 내용 — "상품 구매: …", "사진 해금: …", "결제 적립: …" 처럼 무엇에 썼는지/무엇을 샀는지.
    description: Optional[str] = None
    #: 이 거래 직후의 잔여 크레딧(유상+무상). 결제대행사 포인트충전 입점조건이 요구하는
    #: "충전·차감 내역과 잔여 포인트"를 내역 한 줄마다 맞춰 볼 수 있게 한다.
    balance_after: Optional[int] = None


class PaymentListResponse(BaseModel):
    items: list[PaymentRow]
