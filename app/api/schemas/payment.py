"""결제 API 의 요청·응답 모양.

`amount` 를 **요청으로 받지 않는다.** 금액은 서버가 `credit_package` 에서 읽는다.
클라이언트가 금액을 보내는 순간 그 값을 믿을지 말지를 매번 판단해야 하는데, 아예
받지 않으면 판단할 일이 없다.

카드번호도 **받지 않는다.** 포트원 V2 는 클라이언트 SDK 가 카드를 포트원에 직접
넘기고 빌링키만 돌려받는다. 그래서 이 파일에 카드 필드가 없고, 앞으로도 두지 않는다.
"""

from __future__ import annotations

from datetime import datetime
from typing import Literal, Optional, Union

from pydantic import BaseModel, Field


class PreparePaymentRequest(BaseModel):
    credit_package_id: int


class PreparePaymentResponse(BaseModel):
    """결제창에 그대로 넘길 값들. 클라이언트는 여기 있는 값만 쓴다.

    포트원 브라우저 SDK 의 `PortOne.requestPayment()` 인자와 이름을 맞춰 두었다 —
    클라이언트에서 이름을 다시 매핑하다 틀리는 일을 줄인다.
    """

    store_id: str
    #: 단건 결제(`requestPayment`)에 쓸 채널.
    channel_key: str
    #: 빌링키 발급(`requestIssueBillingKey`)에 쓸 채널. **단건 것과 다를 수 있다** —
    #: 일반결제와 정기결제는 계약이 따로 돌기 때문이다.
    #:
    #: 정기결제 계약이 아직이면 `None` 이다. 그때 클라이언트는 카드 등록 버튼을
    #: 내려야 한다 — 단건 채널로 대신 열면 결제창이 거절하고, 사용자에게는
    #: "카드 등록이 중단되었습니다" 로만 보인다.
    billing_channel_key: Optional[str]
    #: 포트원 `paymentId`. 우리 주문번호와 같은 값이다.
    payment_id: str
    order_name: str
    #: 사람이 읽는 금액(표시용). KRW 는 원 정수(1000), 해외는 현지 통화(0.99 USD, 120 JPY).
    #: KRW 에서는 `portone_total_amount` 와 같은 값이다.
    total_amount: Union[int, float]
    #: 포트원 SDK `totalAmount` 에 그대로 넘길 금액 — **통화의 최소 단위 정수**
    #: (KRW 1000, USD 99 = 0.99달러, JPY 120). 서버가 정하고 사전등록했으므로 고쳐
    #: 보내도 포트원이 거절한다.
    portone_total_amount: int
    #: ISO 4217. 포트원 SDK `currency` 에는 "CURRENCY_" 접두사를 붙여 넘긴다.
    currency: str
    #: 접속 국가(ISO alpha-2). 서버가 이 값으로 결제수단과 통화를 정했다.
    country: str = "KR"
    #: "card" 면 `PortOne.requestPayment`(payMethod=`pay_method`), "paypal" 이면
    #: `PortOne.loadPaymentUI`(uiType=`ui_type`)를 부른다.
    payment_method: Literal["card", "paypal"] = "card"
    #: 카드 결제의 포트원 `payMethod`. PayPal 이면 None.
    pay_method: Optional[str] = None
    #: PayPal 결제의 포트원 `uiType`("PAYPAL_SPB"). 카드면 None.
    ui_type: Optional[str] = None
    #: 모바일 결제창이 돌아올 주소(앱 스킴도 된다).
    redirect_url: str
    #: 구매자 정보. **KG이니시스 V2 일반결제는 이메일·휴대폰번호·이름을 모두 요구한다** —
    #: 하나라도 없으면 결제창이 뜨기 전에 SDK 가 거절한다
    #: ("구매자 …는 필수 입력입니다").
    #:
    #: 서버가 아는 만큼 내려 주고 나머지는 클라이언트가 받는다. 휴대폰번호는 지금
    #: 어디에도 저장하지 않으므로 **항상 클라이언트가 받아야 한다**
    #: (본인인증 결과에서 가져오려면 `member_identity` 에 번호를 남겨야 한다).
    customer_email: Optional[str]
    customer_name: Optional[str]
    #: 결제창을 여는 쪽. "portone" 이면 위 포트원 값들로, "paypal" 이면 PayPal JS SDK 를
    #: `paypal_client_id` 로 불러 Buttons 의 `createOrder` 에 `paypal_order_id` 를 돌려준다.
    #: 승인되면 `/payments/{payment_id}/complete` 를 부른다(서버가 capture 한다).
    provider: Literal["portone", "paypal"] = "portone"
    paypal_order_id: Optional[str] = None
    paypal_client_id: Optional[str] = None


class PaymentResponse(BaseModel):
    order_id: Optional[str]
    status: Optional[str]
    #: 통화의 최소 단위 정수(KRW 원, USD 센트). 화면에는 `display_amount` 를 쓴다.
    amount: Optional[int]
    currency: Optional[str]
    #: 사람이 읽는 금액(0.99 USD, 1000 KRW).
    display_amount: Optional[Union[int, float]] = None
    goods_name: Optional[str]
    pay_method: Optional[str]
    receipt_url: Optional[str]
    result_code: Optional[str]
    result_msg: Optional[str]
    approved_at: Optional[datetime]
    cancelled_at: Optional[datetime]
    cancelled_amount: Optional[int]
    granted_credit: Optional[int]


class CancelPaymentRequest(BaseModel):
    reason: str = Field(min_length=1, max_length=100)
    #: 비우면 전액취소. 주문 통화의 **최소 단위 정수**다(USD 면 센트).
    cancel_amount: Optional[int] = Field(default=None, ge=1)


class AdminCancelPaymentRequest(CancelPaymentRequest):
    """관리자 강제 취소. 본인 취소와 달리 **누가 했는지**를 반드시 받는다.

    가드를 넘겨 남의 결제를 취소하는 창구라, 사유만 남기고 사람을 안 남기면
    나중에 물어볼 곳이 없다. 공유 토큰이라 서버가 신원을 알 수 없으므로 호출자가
    적어 준 것을 그대로 믿는다 — 완전한 증명이 아니라 **추적의 실마리**다.
    """

    actor: str = Field(min_length=1, max_length=100)


class BillingKeyRegisterRequest(BaseModel):
    """클라이언트 SDK 가 발급받아 온 빌링키.

    나이스페이 때 여기 있던 카드번호·유효기간·비밀번호·생년월일은 전부 사라졌다.
    서버는 이제 카드 원문을 보지 않는다.
    """

    billing_key: str = Field(min_length=1, max_length=255)


class BillingKeyItem(BaseModel):
    id: int
    card_name: Optional[str]
    masked_card_no: Optional[str]
    created_at: datetime


class BillingKeyListResponse(BaseModel):
    items: list[BillingKeyItem]


class BillingChargeRequest(BaseModel):
    billing_key_id: int
    credit_package_id: int
