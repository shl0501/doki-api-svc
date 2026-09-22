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


class PaymentListResponse(BaseModel):
    items: list[PaymentRow]
