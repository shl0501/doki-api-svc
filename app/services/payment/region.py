"""접속 국가로 결제수단·통화·금액을 정한다.

## 나누는 기준

    KR(또는 국가를 모름)   KG이니시스 카드, KRW. 지금까지와 같다
    그 밖의 나라           포트원 V2 를 거친 PayPal, 현지 통화

국가는 CloudFront 가 붙여 주는 `CloudFront-Viewer-Country` 헤더에서 읽는다. 단,
원본 비밀 헤더 `X-Origin-Verify` 가 `CLOUDFRONT_ORIGIN_SECRET` 과 같을 때만 믿는다(ALB 가
공개로 열려 있어 국가 헤더를 위조할 수 있다). 비밀이 비었거나 다르면, 또 헤더가 없거나
모양이 틀리면 KR 로 본다 — 지금 동작을 바꾸지 않는 쪽이 기본값이고, 비밀을 넣기 전에는
해외 판정이 꺼진다.
DEBUG 에서만 `X-Debug-Country` 로 덮어쓸 수 있다(운영에서는 무시한다).

## 금액은 통화의 최소 단위 정수다

포트원 V2 의 `totalAmount`·`amount.total`·취소 `amount` 는 전부 정수이고, 해외 통화는
ISO 4217 최소 단위(minor unit) 기준이다. 브라우저 SDK 타입 설명(`@portone/browser-sdk`
0.1.9 `PaymentRequestBase.totalAmount`)이 그렇게 적고 있다:

    KRW: 1배 / USD: 100배(0.99 USD → 99) / JPY: 1배(120 JPY → 120)

그래서 `payment.amount`·`payment.cancelled_amount` 에도 **최소 단위 정수**를 넣는다.
KRW 는 최소 단위가 원이라 기존 행과 뜻이 같고, 스키마를 바꿀 필요가 없다. 사람이 읽는
금액(0.99)은 응답을 만들 때만 계산한다.

## 지원 통화를 코드에 묶어 둔 이유

통화마다 소수 자릿수(지수)는 프로토콜 상수다. 운영자가 설정에서 지수를 잘못 적으면
100배 틀린 금액이 결제된다. 그래서 지수표는 코드에 두고, 설정은 이 표에 있는 통화만
쓸 수 있다. PayPal 은 TWD·HUF 를 소수 없이 받는 등 ISO 와 어긋나는 통화가 있어,
확인한 통화만 넣었다.
"""

from __future__ import annotations

import hmac
import re
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation

from sqlalchemy.ext.asyncio import AsyncSession
from starlette.requests import Request

from app.config import Settings
from app.models.credit.credit_package import CreditPackage
from app.services import app_settings

HOME_COUNTRY = "KR"
CURRENCY_KRW = "KRW"

METHOD_CARD = "card"
METHOD_PAYPAL = "paypal"

#: 포트원 브라우저 SDK `loadPaymentUI` 의 PayPal 일반결제 버튼 종류.
PAYPAL_UI_TYPE = "PAYPAL_SPB"
#: 포트원 브라우저 SDK `requestPayment` 의 카드 결제수단.
CARD_PAY_METHOD = "CARD"

COUNTRY_HEADER = "CloudFront-Viewer-Country"
COUNTRY_REGION_HEADER = "CloudFront-Viewer-Country-Region"
DEBUG_COUNTRY_HEADER = "X-Debug-Country"
#: CloudFront 원본 사용자 지정 헤더. 이 값이 `CLOUDFRONT_ORIGIN_SECRET` 과 같아야
#: CloudFront 를 거친 요청으로 보고 국가 헤더를 믿는다.
ORIGIN_VERIFY_HEADER = "X-Origin-Verify"
_SUBDIVISION = re.compile(r"^[A-Z0-9]{1,3}$")

#: ISO 4217 최소 단위 지수. 여기에 없는 통화는 설정에 적어도 거절된다.
MINOR_UNIT_EXPONENT: dict[str, int] = {
    "KRW": 0,
    "USD": 2,
    "JPY": 0,
    "EUR": 2,
    "GBP": 2,
    "AUD": 2,
    "CAD": 2,
}

#: 국가→통화 표에서 "그 밖의 모든 나라"를 뜻하는 키.
DEFAULT_COUNTRY_KEY = "*"

_COUNTRY = re.compile(r"^[A-Z]{2}$")


@dataclass(frozen=True)
class PaymentRegion:
    country: str
    method: str
    currency: str

    @property
    def is_overseas(self) -> bool:
        return self.method == METHOD_PAYPAL


def _normalize_country(raw: str | None) -> str | None:
    value = (raw or "").strip().upper()
    # "XX" 는 나라를 모른다는 표시다. 모르면 국내(가장 엄격한 규칙)로 떨어지게 None.
    if value == "XX":
        return None
    return value if _COUNTRY.match(value) else None


def from_cloudfront(request: Request, settings: Settings) -> bool:
    """CloudFront 를 거친 요청인가. 원본 비밀 헤더가 설정값과 같을 때만 참이다.

    ALB 주소가 공개로 열려 있어 `CloudFront-Viewer-Country` 는 누구나 적어 보낼 수 있다.
    해외로 위장하면 국내 본인인증 게이트를 건너뛰므로, CloudFront 만 아는 비밀
    (`X-Origin-Verify`, infra 의 origin custom_header)이 맞을 때만 국가 헤더를 믿는다.
    **비밀이 설정되지 않았으면 언제나 거짓이다(fail closed)** — 그동안은 모두 KR 로 본다.
    """
    secret = settings.cloudfront_origin_secret.strip()
    presented = request.headers.get(ORIGIN_VERIFY_HEADER) or ""
    if not secret or not presented:
        return False
    return hmac.compare_digest(presented.encode(), secret.encode())


def viewer_location(request: Request, settings: Settings) -> tuple[str, str | None]:
    """요청이 들어온 (국가 ISO alpha-2, 주·지역 코드). 모르면 ("KR", None).

    결제수단 판정과 다른 국가별 정책(예: 해외 성인 게이트)이 함께 쓰는 공용 판정이다.
    국가 헤더는 `from_cloudfront` 가 참일 때만 믿는다. DEBUG 에서는 `X-Debug-Country`
    로 국가를 덮어쓸 수 있다(주는 None).
    """
    if settings.debug:
        forced = _normalize_country(request.headers.get(DEBUG_COUNTRY_HEADER))
        if forced:
            return forced, None
    if not from_cloudfront(request, settings):
        return HOME_COUNTRY, None
    country = _normalize_country(request.headers.get(COUNTRY_HEADER))
    if country is None:
        return HOME_COUNTRY, None
    subdivision = (request.headers.get(COUNTRY_REGION_HEADER) or "").strip().upper()
    return country, subdivision if _SUBDIVISION.match(subdivision) else None


def viewer_country(request: Request, settings: Settings) -> str:
    """요청이 들어온 국가(ISO alpha-2). 모르면 KR."""
    return viewer_location(request, settings)[0]


def region_for(country: str, country_currency: dict[str, str]) -> PaymentRegion:
    if country == HOME_COUNTRY:
        return PaymentRegion(country=country, method=METHOD_CARD, currency=CURRENCY_KRW)
    currency = country_currency.get(country) or country_currency[DEFAULT_COUNTRY_KEY]
    return PaymentRegion(country=country, method=METHOD_PAYPAL, currency=currency)


def to_minor(amount: str, currency: str) -> int:
    """"0.99" USD → 99. 최소 단위보다 잘게 적힌 금액은 거절한다(반올림하지 않는다)."""
    exponent = MINOR_UNIT_EXPONENT[currency]
    try:
        value = Decimal(str(amount).strip())
    except InvalidOperation as exc:
        raise ValueError(f"not a number: {amount!r}") from exc
    scaled = value.scaleb(exponent)
    if scaled != scaled.to_integral_value():
        raise ValueError(f"{amount} {currency} is finer than the currency's minor unit")
    minor = int(scaled)
    if minor <= 0:
        raise ValueError(f"{amount} {currency} must be positive")
    return minor


def to_display(minor: int, currency: str) -> int | float:
    """99 USD(센트) → 0.99. 소수가 없는 통화는 정수로 낸다."""
    exponent = MINOR_UNIT_EXPONENT.get(currency, 0)
    if exponent == 0:
        return int(minor)
    return float(Decimal(int(minor)).scaleb(-exponent))


def format_amount(minor: int, currency: str) -> str:
    """메일 같은 사람용 문구. 99 USD → "0.99 USD", 1000 KRW → "1,000 KRW"."""
    exponent = MINOR_UNIT_EXPONENT.get(currency, 0)
    value = Decimal(int(minor)).scaleb(-exponent)
    return f"{value:,.{exponent}f} {currency}"


def payment_available(region: PaymentRegion, settings: Settings) -> bool:
    """이 지역의 결제수단이 지금 열려 있는가(키·채널 설정 기준)."""
    if not settings.commerce_ready:
        return False
    if region.is_overseas:
        return settings.paypal_direct_enabled or bool(settings.portone_paypal_channel_key.strip())
    return bool(settings.portone_channel_key.strip())


def channel_key_for(region: PaymentRegion, settings: Settings) -> str:
    if region.is_overseas:
        return settings.portone_paypal_channel_key.strip()
    return settings.portone_channel_key.strip()


@dataclass(frozen=True)
class RegionalPricing:
    """한 요청에서 쓰는 지역과 가격표. 국내면 가격표가 비어 있다(원화 정가를 쓴다)."""

    region: PaymentRegion
    prices: dict[str, dict[str, int]]

    def minor_price(self, package: CreditPackage) -> int | None:
        """이 지역에서 이 상품의 최소 단위 금액. None 이면 이 지역에서는 팔지 않는다."""
        if not self.region.is_overseas:
            price = int(package.price or 0)
            return price if price > 0 else None
        return (self.prices.get(str(package.id)) or {}).get(self.region.currency)


async def regional_pricing(
    db: AsyncSession, country: str, *, in_transaction: bool = False
) -> RegionalPricing:
    """국가로 지역을 정하고 그 지역 가격표를 읽는다.

    `in_transaction` 은 주문을 만드는 자리(돈이 움직인다)에서 켠다 — 운영자가 가격을 바꾼
    직후의 주문이 30초 담아 둔 옛 가격으로 나가면 안 된다(ADR-0026).
    """
    if country == HOME_COUNTRY:
        return RegionalPricing(region=region_for(country, {}), prices={})
    read = app_settings.read_in_transaction if in_transaction else app_settings.get
    country_currency = await read(db, app_settings.PAYMENT_OVERSEAS_COUNTRY_CURRENCY)
    prices = await read(db, app_settings.PAYMENT_OVERSEAS_PRICES)
    return RegionalPricing(region=region_for(country, country_currency), prices=prices)
