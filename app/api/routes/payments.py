"""포트원 결제 라우트.

## 경로 순서에 주의

`/payments/billing/...` 을 `/payments/{order_id}` **보다 먼저** 선언한다. FastAPI 는
선언 순서로 매칭하므로 반대로 두면 "billing" 이 주문번호로 잡혀 빌링 라우트가
영영 안 열린다.

## 인증이 없는 라우트는 하나뿐이다

`/portone/webhook` 만 우리 JWT 없이 열려 있다. 포트원 서버가 부르기 때문이고,
대신 **웹훅 서명으로 인증한다**(`portone/webhook_signature.py`). 여기서 서명 검증을
빼면 누구나 임의의 결제 성공을 밀어 넣을 수 있다.

나이스페이 때 있던 `/nicepay/return` 은 사라졌다. 포트원은 결제 결과를 우리 서버로
POST 하지 않는다 — 클라이언트가 `/{order_id}/complete` 를 부르고, 서버는 그 말을
믿지 않고 포트원에 직접 조회한다. 그래서 이 라우트는 **로그인한 본인만** 부를 수
있고, 남의 주문번호를 넣어도 자기 것이 아니면 404 다.
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import httpx
from fastapi import APIRouter, Depends, Header, HTTPException, Request, Response, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.services.credit.offers import is_package_on_sale
from app.services.payment.orders import CURRENCY_KRW
from app.api.deps import get_required_member_id
from app.api.schemas.payment import (
    BillingChargeRequest,
    BillingKeyItem,
    BillingKeyListResponse,
    BillingKeyRegisterRequest,
    CancelPaymentRequest,
    PaymentResponse,
    PreparePaymentRequest,
    PreparePaymentResponse,
)
from app.config import Settings, get_settings
from app.db.session import get_db
from app.models.credit.payment import Payment
from app.models.member.member import Member
from app.services import app_settings
from app.services.credit import get_balance
from app.services.identity import get_identity, is_adult
from app.services.viewer_region import current_viewer_region
from app.services.payment import (
    BillingChargeConflict,
    BillingChargeUnavailable,
    BillingKeyNotFound,
    PaymentAmountMismatch,
    PaymentConflict,
    PaymentPrepareConflict,
    cancel_payment,
    charge_with_billing_key,
    complete_payment,
    expire_billing_key,
    get_member_order,
    get_package,
    goods_name_for,
    handle_webhook,
    list_billing_keys,
    prepare_payment,
    register_billing_key,
    verify_webhook,
)
from app.services.payment.credit_expiry import CreditGrantUnavailable
from app.services.payment.paypal import (
    PROVIDER_PAYPAL,
    PayPalApiError,
    PayPalClient,
    PayPalError,
    PayPalNotConfigured,
    PayPalTransportError,
    complete_paypal_payment,
    prepare_paypal_payment,
)
from app.services.payment.portone.client import PortOneClient
from app.services.payment.region import (
    CARD_PAY_METHOD,
    HOME_COUNTRY,
    PAYPAL_UI_TYPE,
    channel_key_for,
    regional_pricing,
    to_display,
    viewer_country,
)
from app.services.payment.portone.errors import (
    PortOneApiError,
    PortOneNotConfigured,
    PortOneTransportError,
    PortOneWebhookVerificationError,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1/payments", tags=["payments"])


def get_portone_client(request: Request) -> PortOneClient:
    """lifespan 이 만들어 둔 공유 클라이언트를 쓴다. 없으면 일회용으로 연다.

    시크릿이 없으면 여기서 503 으로 끊는다 — 결제는 "설정이 없으면 조용히 넘어가는"
    기능이 아니다.
    """
    settings = get_settings()
    if not settings.commerce_ready:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="결제를 준비 중입니다.",
        )
    client: httpx.AsyncClient | None = getattr(request.app.state, "portone_http", None)
    return PortOneClient(settings, client)


def get_paypal_client(request: Request) -> PayPalClient:
    """PayPal 직접 연동 클라이언트. 키가 없어도 만든다 — 쓰는 자리에서 판정한다."""
    client: httpx.AsyncClient | None = getattr(request.app.state, "portone_http", None)
    return PayPalClient(get_settings(), client)


async def require_adult_member(
    db: AsyncSession = Depends(get_db),
    member_id: int = Depends(get_required_member_id),
) -> int:
    await enforce_adult(db, member_id)
    return member_id


async def enforce_adult(db: AsyncSession, member_id: int) -> None:
    """성인인증(휴대폰 본인인증)을 통과한 회원만 결제에 들여보낸다.

    `PAYMENT_ADULT_REQUIRED` 가 꺼져 있으면 통과다 — 본인인증(KCP) 계약이 열리기
    전에도 결제는 열려 있어야 한다.

    켜져 있으면 두 가지를 구분해서 끊는다. 클라이언트가 다음 행동을 달리해야
    하기 때문이다.

        IDENTITY_VERIFICATION_REQUIRED   아직 인증을 안 했다 → 인증 화면으로 안내
        ADULT_REQUIRED                   인증했지만 연 나이 미성년 → 안내해도 소용없다

    성인 판정(연 나이, 청소년보호법)은 `services.identity.is_adult` 가 한다.

    해외 접속은 묻지 않는다(2026-10-24) — 휴대폰 본인인증(KCP)은 한국 번호 전용이라 해외
    회원은 통과할 수 없다. 해외는 성인 콘텐츠도 "18세 이상" 확인만 받는다.
    """
    if not get_settings().payment_adult_required:
        return
    if not current_viewer_region().is_domestic:
        return
    identity = await get_identity(db, member_id)
    if identity is None or identity.verified_at is None:
        raise HTTPException(
            status_code=403,
            detail={
                "code": "IDENTITY_VERIFICATION_REQUIRED",
                "message": "결제 전에 휴대폰 본인인증이 필요합니다.",
            },
        )
    if not is_adult(identity):
        raise HTTPException(
            status_code=403,
            detail={
                "code": "ADULT_REQUIRED",
                "message": "미성년 회원은 크레딧을 결제할 수 없습니다.",
            },
        )


def require_billing_channel() -> None:
    """정기결제 계약이 아직이면 여기서 끊는다.

    단건 결제와 **계약이 따로 돌기** 때문에, 단건만 열린 시점이 실제로 존재한다.
    그때 정기결제를 단건 채널로 대신 열면 포트원이 거절하고 사용자에게는
    "카드 등록이 중단되었습니다" 로만 보인다 — 우리 쪽에서 먼저 끊고 이유를 말한다.
    """
    if not get_settings().portone_billing_enabled:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="정기결제는 아직 준비되지 않았습니다.",
        )


async def require_billing_region(db: AsyncSession = Depends(get_db)) -> None:
    """빌링키 등록·결제를 여는 나라는 정책 값 `payment.billing.allowed_countries` 가 정한다.

    지금은 KR 하나다(2026-10-28 결정 — 해외는 PayPal 단건 결제로 산다). 나라를 늘릴 때
    코드를 고치지 않도록 정책 값으로 뒀다(ADR-0026). 돈이 움직이는 자리라 캐시를 거치지
    않고 트랜잭션 안에서 읽는다. 접속 국가는 성인 판정(`enforce_adult`)과 같은 곳에서 읽는다.
    """
    try:
        allowed = await app_settings.read_in_transaction(
            db, app_settings.PAYMENT_BILLING_ALLOWED_COUNTRIES
        )
    except app_settings.AppSettingError:
        # 값이 없거나 틀리면 닫는다 — 어느 나라에 열지 모르는 채로 카드를 긁지 않는다.
        logger.error("payment.billing.allowed_countries is unavailable; billing closed")
        allowed = frozenset()
    if current_viewer_region().country not in allowed:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={
                "code": "PAYMENT_METHOD_UNAVAILABLE",
                "message": "이 지역에서는 저장한 카드로 결제할 수 없습니다.",
            },
        )


def _grant_unavailable(exc: CreditGrantUnavailable) -> HTTPException:
    """적립할 만료 설정을 못 읽었다. 결제를 열지 않았거나, 이미 결제된 건은 되돌리는 중이다."""
    return HTTPException(status_code=503, detail={"code": exc.code, "message": exc.message})


def _payment_response(payment: Payment) -> PaymentResponse:
    granted = int(payment.granted_paid_credit or 0) + int(payment.granted_bonus_credit or 0)
    return PaymentResponse(
        order_id=payment.order_no,
        status=payment.status,
        amount=int(payment.amount) if payment.amount is not None else None,
        currency=payment.currency,
        display_amount=to_display(int(payment.amount), payment.currency or CURRENCY_KRW)
        if payment.amount is not None
        else None,
        goods_name=payment.goods_name,
        pay_method=payment.pay_method,
        receipt_url=payment.receipt_url,
        result_code=payment.result_code,
        result_msg=payment.result_msg,
        approved_at=payment.approved_at,
        cancelled_at=payment.cancelled_at,
        cancelled_amount=payment.cancelled_amount,
        granted_credit=granted or None,
    )


# ── 빌링(정기결제) ────────────────────────────────────────────────
# `/{order_id}` 보다 먼저 선언한다(모듈 설명 참고).


@router.get("/billing/keys", response_model=BillingKeyListResponse)
async def billing_keys(
    db: AsyncSession = Depends(get_db),
    member_id: int = Depends(get_required_member_id),
):
    rows = await list_billing_keys(db, member_id)
    return BillingKeyListResponse(
        items=[
            BillingKeyItem(
                id=r.id,
                card_name=r.card_name,
                masked_card_no=r.masked_card_no,
                created_at=r.created_at,
            )
            for r in rows
        ]
    )


@router.post(
    "/billing/keys",
    response_model=BillingKeyItem,
    status_code=201,
    dependencies=[Depends(require_billing_channel), Depends(require_billing_region)],
)
async def create_billing_key(
    body: BillingKeyRegisterRequest,
    db: AsyncSession = Depends(get_db),
    member_id: int = Depends(get_required_member_id),
    client: PortOneClient = Depends(get_portone_client),
):
    """클라이언트 SDK 가 발급받아 온 빌링키를 확인하고 등록한다.

    카드정보는 이 서버를 지나가지 않는다 — 앱이 포트원에 직접 넘긴다.
    """
    try:
        row = await register_billing_key(
            db, client, member_id=member_id, billing_key=body.billing_key
        )
    except (BillingKeyNotFound, PortOneApiError) as exc:
        # 우리 상점의 빌링키가 아니거나, 이미 삭제됐거나, 다른 회원이 등록한 키다.
        # 어느 쪽인지 알려 주지 않는다 — 남의 카드가 등록돼 있다는 사실도 정보다.
        logger.info("billing key registration refused member=%s reason=%s", member_id, exc)
        raise HTTPException(status_code=400, detail="등록할 수 없는 결제수단입니다.")
    except PortOneTransportError:
        raise HTTPException(status_code=502, detail="결제사와 통신하지 못했습니다.")
    return BillingKeyItem(
        id=row.id,
        card_name=row.card_name,
        masked_card_no=row.masked_card_no,
        created_at=row.created_at,
    )


@router.delete("/billing/keys/{billing_key_id}", status_code=204)
async def delete_billing_key(
    billing_key_id: int,
    db: AsyncSession = Depends(get_db),
    member_id: int = Depends(get_required_member_id),
    client: PortOneClient = Depends(get_portone_client),
):
    try:
        await expire_billing_key(
            db, client, member_id=member_id, billing_key_id=billing_key_id
        )
    except BillingKeyNotFound:
        raise HTTPException(status_code=404, detail="등록된 결제수단이 아닙니다.")
    return Response(status_code=204)


@router.post(
    "/billing/charge",
    response_model=PaymentResponse,
    dependencies=[Depends(require_billing_channel), Depends(require_billing_region)],
)
async def billing_charge(
    body: BillingChargeRequest,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    db: AsyncSession = Depends(get_db),
    member_id: int = Depends(require_adult_member),
    client: PortOneClient = Depends(get_portone_client),
    settings: Settings = Depends(get_settings),
):
    """등록된 빌링키로 결제창 없이 바로 충전한다.

    `Idempotency-Key` 는 필수다. 앱은 사용자가 결제를 누를 때마다 키를 새로 만들고,
    응답을 못 받은 재시도에만 같은 키를 쓴다. 같은 키는 결제를 다시 걸지 않고 처음
    결제의 결과를 낸다(`charge_with_billing_key`).
    """
    request_key = (idempotency_key or "").strip()
    if not request_key or len(request_key) > 64:
        raise HTTPException(status_code=400, detail="Idempotency-Key가 올바르지 않습니다.")
    try:
        payment = await charge_with_billing_key(
            db,
            client,
            settings,
            member_id=member_id,
            billing_key_id=body.billing_key_id,
            credit_package_id=body.credit_package_id,
            idempotency_key=request_key,
            customer_email=await db.scalar(
                select(Member.email).where(Member.id == member_id)
            ),
        )
    except CreditGrantUnavailable as exc:
        raise _grant_unavailable(exc)
    except BillingChargeUnavailable as exc:
        if exc.code is None:
            raise HTTPException(status_code=404, detail=str(exc))
        raise HTTPException(
            status_code=409, detail={"code": exc.code, "message": str(exc)}
        )
    except BillingChargeConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    except BillingKeyNotFound:
        raise HTTPException(status_code=404, detail="등록된 결제수단이 아닙니다.")
    except PaymentAmountMismatch:
        logger.exception("portone billing charge amount mismatch")
        raise HTTPException(status_code=400, detail="결제 금액이 올바르지 않습니다.")
    except PortOneTransportError:
        # 결제됐는지 모른다. 주문은 APPROVING 으로 남고, 같은 키 재요청이나 worker 가
        # 임대가 끝난 뒤 조회로 정한다.
        raise HTTPException(status_code=502, detail="결제 결과를 확인하지 못했습니다.")
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    return _payment_response(payment)


# ── 웹훅 ──────────────────────────────────────────────────────────
# `/{order_id}` 보다 먼저 선언한다 — "portone" 이 주문번호로 잡히면 안 된다.


async def verified_portone_webhook_body(
    request: Request,
    settings: Settings = Depends(get_settings),
) -> bytes:
    """포트원 웹훅의 서명을 확인하고 원문 바이트를 낸다. 시크릿이 없거나 틀리면 401.

    본문을 **파싱하지 않고 바이트 그대로** 검증한다 — 서명이 원문에 대해 계산되므로
    dict 로 바꿨다가 다시 직렬화하면 검증이 100% 실패한다.
    """
    body = await request.body()
    try:
        verify_webhook(settings, body=body, headers=request.headers)
    except PortOneWebhookVerificationError as exc:
        logger.warning("portone webhook 서명 검증 실패: %s", exc)
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail="웹훅 서명이 맞지 않습니다."
        ) from exc
    return body


@router.post("/portone/webhook")
async def portone_webhook(
    body: bytes = Depends(verified_portone_webhook_body),
    db: AsyncSession = Depends(get_db),
    client: PortOneClient = Depends(get_portone_client),
    settings: Settings = Depends(get_settings),
):
    """포트원 결제 상태 통지.

    서명은 의존성이 먼저 확인한다(틀리면 401, 행을 남기지 않음). 서명을 통과한 통지는
    **무슨 일이 있어도 200 을 돌려준다.** 우리 처리 실패로 5xx 를 내면 포트원이
    계속 재전송하는데, 재전송으로 고쳐질 실패가 아니다. 받은 사실은
    `payment_webhook` 에 남으므로 나중에 다시 처리할 수 있다.
    """
    ok = Response(content="OK", media_type="text/plain;charset=utf-8")
    try:
        result = await handle_webhook(db, settings, client, body=body)
        logger.info("portone webhook handled: %s", result)
    except Exception:
        logger.exception("portone webhook 처리에 실패했다 — 기록은 남아 있다")
    return ok


# ── 일반 결제 ─────────────────────────────────────────────────────


@router.post("/prepare", response_model=PreparePaymentResponse)
async def prepare(
    body: PreparePaymentRequest,
    request: Request,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    db: AsyncSession = Depends(get_db),
    member_id: int = Depends(get_required_member_id),
    client: PortOneClient = Depends(get_portone_client),
    paypal: PayPalClient = Depends(get_paypal_client),
    settings: Settings = Depends(get_settings),
):
    """주문을 만들고 결제창에 넘길 값을 낸다. 금액·통화·결제수단은 서버가 정한다.

    접속 국가(`CloudFront-Viewer-Country`)가 KR 이면 KG이니시스 카드·KRW, 그 밖이면
    PayPal·현지 통화다(`services/payment/region.py`). 클라이언트가 보낸 가격·통화는
    받지 않는다.

    금액을 포트원에도 **사전등록**한다. 그래야 결제창이 다른 금액으로 요청했을 때
    돈이 빠지기 전에 포트원이 거절한다.

    해외(PayPal) 결제는 휴대폰 본인인증(KCP, 한국 번호 전용)을 요구하지 않는다 —
    PayPal 계정이 약관상 성인이다. 성인 콘텐츠 접근 판정은 이와 무관하게 그대로다.
    """
    country = viewer_country(request, settings)
    if country == HOME_COUNTRY:
        await enforce_adult(db, member_id)
    if not settings.portone_redirect_url.strip():
        raise HTTPException(
            status_code=503, detail="결제 redirectUrl 이 설정되지 않았습니다."
        )

    pricing = await regional_pricing(db, country, in_transaction=True)
    region = pricing.region
    # 해외는 PayPal 직접 연동 키가 있으면 그쪽을 먼저 쓴다(포트원 PayPal 채널 불필요).
    paypal_direct = region.is_overseas and settings.paypal_direct_enabled
    channel_key = "" if paypal_direct else channel_key_for(region, settings)
    if not channel_key and not paypal_direct:
        raise HTTPException(
            status_code=503,
            detail={
                "code": "PAYMENT_METHOD_UNAVAILABLE",
                "message": "이 지역의 결제수단이 아직 준비되지 않았습니다.",
            }
            if region.is_overseas
            else "결제 채널이 설정되지 않았습니다.",
        )

    package = await get_package(db, body.credit_package_id)
    if package is None:
        raise HTTPException(status_code=404, detail="크레딧 패키지를 찾을 수 없습니다.")
    if not await is_package_on_sale(db, package):
        raise HTTPException(
            status_code=409,
            detail={
                "code": "OFFER_NOT_AVAILABLE",
                "message": "지금은 구매할 수 없는 상품입니다.",
            },
        )
    minor_price = pricing.minor_price(package)
    if region.is_overseas and minor_price is None:
        raise HTTPException(
            status_code=409,
            detail={
                "code": "NOT_AVAILABLE_IN_REGION",
                "message": "이 지역에서는 구매할 수 없는 상품입니다.",
            },
        )
    request_key = (idempotency_key or uuid4().hex).strip()
    if not request_key or len(request_key) > 64:
        raise HTTPException(status_code=400, detail="Idempotency-Key가 올바르지 않습니다.")
    if paypal_direct:
        return await _prepare_paypal_direct(
            db,
            paypal,
            settings,
            member_id=member_id,
            package=package,
            request_key=request_key,
            amount=int(minor_price or 0),
            region_country=region.country,
            currency=region.currency,
            store_id=client.store_id,
        )
    try:
        payment = await prepare_payment(
            db,
            client,
            member_id=member_id,
            package=package,
            idempotency_key=request_key,
            amount=minor_price if region.is_overseas else None,
            currency=region.currency,
            goods_name=goods_name_for(package, overseas=True) if region.is_overseas else None,
        )
    except CreditGrantUnavailable as exc:
        raise _grant_unavailable(exc)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except PaymentPrepareConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    except PortOneTransportError:
        raise HTTPException(status_code=502, detail="결제사와 통신하지 못했습니다.")
    except PortOneApiError:
        logger.exception("portone pre-register 실패")
        raise HTTPException(status_code=502, detail="결제를 준비하지 못했습니다.")

    order_id = payment.order_no or ""
    amount = int(payment.amount or 0)
    currency = payment.currency or CURRENCY_KRW

    buyer = (
        await db.execute(
            select(Member.email, Member.nickname).where(Member.id == member_id)
        )
    ).first()

    return PreparePaymentResponse(
        store_id=client.store_id,
        channel_key=channel_key,
        # 정기결제(빌링키)는 국내 카드 전용이다. 해외에는 카드 등록을 열지 않는다.
        billing_channel_key=(client.billing_channel_key or None)
        if not region.is_overseas
        else None,
        payment_id=order_id,
        order_name=payment.goods_name or "",
        total_amount=to_display(amount, currency),
        portone_total_amount=amount,
        currency=currency,
        country=region.country,
        payment_method=region.method,
        pay_method=None if region.is_overseas else CARD_PAY_METHOD,
        ui_type=PAYPAL_UI_TYPE if region.is_overseas else None,
        redirect_url=settings.portone_redirect_url.strip(),
        customer_email=buyer.email if buyer else None,
        customer_name=buyer.nickname if buyer else None,
    )


async def _prepare_paypal_direct(
    db: AsyncSession,
    paypal: PayPalClient,
    settings: Settings,
    *,
    member_id: int,
    package,
    request_key: str,
    amount: int,
    region_country: str,
    currency: str,
    store_id: str,
) -> PreparePaymentResponse:
    """해외 결제를 PayPal REST 로 준비한다. 포트원 값은 비워 두고 PayPal 값만 채운다."""
    goods_name = goods_name_for(package, overseas=True)
    try:
        payment = await prepare_paypal_payment(
            db,
            paypal,
            member_id=member_id,
            package=package,
            idempotency_key=request_key,
            amount=amount,
            currency=currency,
            goods_name=goods_name,
        )
    except CreditGrantUnavailable as exc:
        raise _grant_unavailable(exc)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except PaymentPrepareConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    except PayPalTransportError:
        raise HTTPException(status_code=502, detail="결제사와 통신하지 못했습니다.")
    except PayPalNotConfigured:
        logger.exception("paypal 인증 실패")
        raise HTTPException(status_code=503, detail="결제가 설정되지 않았습니다.")
    except PayPalApiError:
        logger.exception("paypal create order 실패")
        raise HTTPException(status_code=502, detail="결제를 준비하지 못했습니다.")

    buyer = (
        await db.execute(select(Member.email, Member.nickname).where(Member.id == member_id))
    ).first()
    total = int(payment.amount or 0)
    return PreparePaymentResponse(
        store_id=store_id,
        channel_key="",
        billing_channel_key=None,
        payment_id=payment.order_no or "",
        order_name=payment.goods_name or goods_name,
        total_amount=to_display(total, currency),
        portone_total_amount=total,
        currency=currency,
        country=region_country,
        payment_method="paypal",
        pay_method=None,
        ui_type=None,
        redirect_url=settings.portone_redirect_url.strip(),
        customer_email=buyer.email if buyer else None,
        customer_name=buyer.nickname if buyer else None,
        provider="paypal",
        paypal_order_id=payment.provider_payment_id,
        paypal_client_id=settings.paypal_client_id.strip(),
    )


@router.get("/{order_id}", response_model=PaymentResponse)
async def payment_detail(
    order_id: str,
    db: AsyncSession = Depends(get_db),
    member_id: int = Depends(get_required_member_id),
):
    payment = await get_member_order(db, member_id=member_id, order_no=order_id)
    if payment is None:
        raise HTTPException(status_code=404, detail="결제 내역을 찾을 수 없습니다.")
    return _payment_response(payment)


@router.post("/{order_id}/complete", response_model=PaymentResponse)
async def complete(
    order_id: str,
    db: AsyncSession = Depends(get_db),
    member_id: int = Depends(get_required_member_id),
    client: PortOneClient = Depends(get_portone_client),
    paypal: PayPalClient = Depends(get_paypal_client),
    settings: Settings = Depends(get_settings),
):
    """결제창이 닫힌 뒤 클라이언트가 부르는 자리. 여기서 확정까지 끝낸다.

    클라이언트가 보내는 것은 주문번호 하나뿐이고, 그마저도 **자기 주문이어야** 한다.
    금액·성공 여부는 전부 포트원에 직접 물어 확인한다.

    이 호출을 못 해도 결제가 사라지지 않는다 — 웹훅이 같은 일을 한다. 그래서 앱이
    죽거나 네트워크가 끊겨도 크레딧은 결국 들어간다.
    """
    owned = await get_member_order(db, member_id=member_id, order_no=order_id)
    if owned is None:
        raise HTTPException(status_code=404, detail="결제 내역을 찾을 수 없습니다.")

    if owned.provider == PROVIDER_PAYPAL:
        try:
            payment = await complete_paypal_payment(db, paypal, settings, order_id=order_id)
        except CreditGrantUnavailable as exc:
            raise _grant_unavailable(exc)
        except PaymentAmountMismatch:
            logger.exception("paypal complete amount mismatch order=%s", order_id)
            raise HTTPException(status_code=400, detail="결제 금액이 올바르지 않습니다.")
        except PaymentConflict as exc:
            raise HTTPException(status_code=409, detail=str(exc))
        except PayPalTransportError:
            raise HTTPException(status_code=502, detail="결제 결과를 확인하지 못했습니다.")
        except PayPalError:
            logger.exception("paypal complete 실패 order=%s", order_id)
            raise HTTPException(status_code=502, detail="결제 결과를 확인하지 못했습니다.")
        return _payment_response(payment)

    try:
        payment = await complete_payment(db, client, settings, order_id=order_id)
    except CreditGrantUnavailable as exc:
        raise _grant_unavailable(exc)
    except PaymentAmountMismatch:
        logger.exception("portone complete amount mismatch order=%s", order_id)
        raise HTTPException(status_code=400, detail="결제 금액이 올바르지 않습니다.")
    except PaymentConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    except PortOneTransportError:
        raise HTTPException(status_code=502, detail="결제 결과를 확인하지 못했습니다.")
    except PortOneNotConfigured:
        raise HTTPException(status_code=503, detail="결제가 설정되지 않았습니다.")
    return _payment_response(payment)


@router.post("/{order_id}/cancel", response_model=PaymentResponse)
async def cancel(
    order_id: str,
    body: CancelPaymentRequest,
    db: AsyncSession = Depends(get_db),
    member_id: int = Depends(get_required_member_id),
    client: PortOneClient = Depends(get_portone_client),
    settings: Settings = Depends(get_settings),
):
    """본인 결제를 취소한다.

    **적립된 크레딧이 그대로 남아 있을 때만 허용한다.** 이 가드가 없으면 300개를
    사서 다 쓰고 환불받는 길이 열린다 — 회수는 잔액 0 에서 멈추므로 그대로 공짜가
    된다. 일부라도 썼으면 고객센터를 거치게 한다(사람이 판단할 문제다).

    **승인 뒤 정해진 기간 안에서만 허용한다**(`payment.self_cancel_days`). 약관의
    청약철회 기간과 같은 값이다. 기간이 지난 결제는 고객센터가 관리자 취소로 처리한다.
    """
    payment = await get_member_order(db, member_id=member_id, order_no=order_id)
    if payment is None:
        raise HTTPException(status_code=404, detail="결제 내역을 찾을 수 없습니다.")
    if payment.provider == PROVIDER_PAYPAL:
        # PayPal 직접 결제의 환불은 아직 운영자가 PayPal 대시보드에서 한다.
        raise HTTPException(
            status_code=409,
            detail={
                "code": "REFUND_VIA_SUPPORT",
                "message": "PayPal 결제 취소는 고객센터로 문의해 주세요.",
            },
        )

    if payment.approved_at is not None:
        cancel_days = await app_settings.read_in_transaction(
            db, app_settings.PAYMENT_SELF_CANCEL_DAYS
        )
        approved_at = payment.approved_at
        if approved_at.tzinfo is None:
            approved_at = approved_at.replace(tzinfo=timezone.utc)
        if datetime.now(timezone.utc) - approved_at > timedelta(days=cancel_days):
            raise HTTPException(
                status_code=409,
                detail={
                    "code": "SELF_CANCEL_WINDOW_EXPIRED",
                    "message": (
                        f"결제 후 {cancel_days}일이 지나 직접 취소할 수 없습니다. "
                        "고객센터로 문의해 주세요."
                    ),
                    "cancel_days": cancel_days,
                },
            )

    granted = int(payment.granted_paid_credit or 0) + int(payment.granted_bonus_credit or 0)
    total, _paid, _free = await get_balance(db, member_id)
    if total < granted:
        raise HTTPException(
            status_code=409,
            detail="이미 사용한 크레딧이 있어 자동 취소할 수 없습니다. 고객센터로 문의해 주세요.",
        )

    try:
        payment = await cancel_payment(
            db,
            client,
            settings,
            payment=payment,
            reason=body.reason,
            cancel_amount=body.cancel_amount,
        )
    except PaymentConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    except PortOneApiError as exc:
        raise HTTPException(status_code=400, detail=exc.message or "취소에 실패했습니다.")
    except PortOneTransportError:
        raise HTTPException(status_code=502, detail="결제사와 통신하지 못했습니다.")
    return _payment_response(payment)
