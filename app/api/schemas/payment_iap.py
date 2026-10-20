"""인앱결제 API 의 요청·응답 모양.

금액·크레딧 수를 **요청으로 받지 않는다.** 크레딧은 스토어 상품 ID → `iap.products` →
`credit_package` 로 서버가 정하고, 금액은 스토어가 서명했거나 알려 준 값만 기록한다.
"""

from __future__ import annotations

from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field


class AppleIapRequest(BaseModel):
    #: StoreKit 2 `Transaction.jwsRepresentation`.
    signed_transaction: str = Field(min_length=1, max_length=20000)


class GoogleIapRequest(BaseModel):
    product_id: str = Field(min_length=1, max_length=255)
    purchase_token: str = Field(min_length=1, max_length=4096)


class IapGrantResponse(BaseModel):
    #: `granted` 이번에 지급했다 · `already_granted` 같은 거래를 이미 지급했다(크레딧 변화 없음).
    status: Literal["granted", "already_granted"]
    #: 이 거래로 지급된(또는 이미 지급됐던) 크레딧 수.
    credits_granted: int
    #: 지금 잔액(유상 + 무상).
    balance: int


class AppleNotificationRequest(BaseModel):
    signedPayload: str = Field(min_length=1)


class AppleIapStatusResponse(BaseModel):
    enabled: bool
    configured: bool
    app_account_token: UUID
