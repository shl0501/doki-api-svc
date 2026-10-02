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


class PaymentListResponse(BaseModel):
    items: list[PaymentRow]
