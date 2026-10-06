from pydantic import BaseModel, Field


class ProductPurchaseRequest(BaseModel):
    expected_credit_price: int = Field(gt=0)
    expected_price_version: int = Field(gt=0)


class ProductPurchaseResponse(BaseModel):
    #: 해외 접속자 무료로 연 경우 0 이고 `status` 가 "free" 다 — "0 = 기록 없는 무료".
    #: null 이 아닌 이유: 앱이 비선택 정수로 디코딩한다. 실제 행 id 는 1 부터다.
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

