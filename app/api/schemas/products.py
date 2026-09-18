from pydantic import BaseModel, Field


class ProductPurchaseRequest(BaseModel):
    expected_credit_price: int = Field(gt=0)
    expected_price_version: int = Field(gt=0)


class ProductPurchaseResponse(BaseModel):
    purchase_id: int
    product_id: int
    status: str
    credit_price: int
    spent_paid_credit: int
    spent_free_credit: int
    balance: int
    paid_credit: int
    free_credit: int
    unlocked_shorts_ids: list[int]
    already_purchased: bool

