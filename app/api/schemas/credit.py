from datetime import datetime
from typing import Literal, Optional, Union

from pydantic import BaseModel, Field


class BalanceResponse(BaseModel):
    balance: int
    paid_credit: int
    free_credit: int


class PackageItem(BaseModel):
    id: int
    credits: int
    #: 사람이 읽는 가격. 국내는 원(정수, 예 1000), 해외는 현지 통화(예 0.99 USD, 120 JPY).
    #: 결제창에 넘길 최소 단위 금액은 `/payments/prepare` 의 `total_amount` 를 쓴다.
    price: Optional[Union[int, float]]
    currency: str = "KRW"
    #: 앱(iOS·안드로이드) 요청에만 실린다. 그 스토어의 상품 ID, 매핑이 없으면 null.
    store_product_id: Optional[str] = None


class PackageListResponse(BaseModel):
    packages: list[PackageItem]
    #: 접속 국가(ISO alpha-2). `CloudFront-Viewer-Country` 가 없으면 "KR".
    country: str = "KR"
    #: 이 국가에서 쓰는 결제수단. KR 은 카드(KG이니시스), 그 밖은 PayPal.
    payment_method: Literal["card", "paypal"] = "card"
    #: 지금 이 결제수단으로 결제할 수 있는가. 채널 키가 비어 있으면 false 다 —
    #: 화면은 구매 버튼을 내리고 안내만 한다.
    payment_available: bool = True
    #: 해외 접속자 무료(`app_config.pricing.overseas_free`)인가. true 면 크레딧이 드는 모든 것이
    #: 무료이고 `payment_available` 은 false 다 — 화면은 충전·가격·결제 진입점을 숨긴다.
    free_access: bool = False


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


class AttendanceStatusResponse(BaseModel):
    """GET /members/me/attendance. 출석했으면 today_day·today_reward 는 오늘 받은 것이고 streak 는
    오늘 포함 연속 일수, 아직이면 streak 는 오늘로 이어질 직전 연속 일수(끊겼으면 0)다."""

    enabled: bool
    rewards: list[int]
    checked_today: bool
    today_day: int
    today_reward: int
    streak: int
    credit_balance: int


class AttendanceCheckInResponse(BaseModel):
    """POST /members/me/attendance. 같은 날 두 번째는 already=true, granted=0."""

    granted: int
    day: int
    streak: int
    checked_today: bool = True
    already: bool
    credit_balance: int


class FeedbackStatusResponse(BaseModel):
    """GET /members/me/feedback. 앱은 ask 가 true 일 때만 묻는다.

    1.0.43 이전 앱은 ask 를 모르고 enabled·submitted 만 본다."""

    enabled: bool
    reward: int
    submitted: bool
    ask: bool


class FeedbackSubmitRequest(BaseModel):
    """POST /members/me/feedback. 별점 1~5, 의견은 비워도 된다(1000자에서 자른다)."""

    rating: int = Field(ge=1, le=5)
    comment: str | None = Field(default=None, max_length=4000)
    platform: Literal["android", "ios", "web"] | None = None
    locale: str | None = Field(default=None, max_length=16)


class FeedbackSubmitResponse(BaseModel):
    """이미 냈으면 already=true, granted=0."""

    granted: int
    already: bool
    credit_balance: int
