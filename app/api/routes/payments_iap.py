"""앱 인앱결제(애플·구글) 라우트 (ADR-0031).

    POST /payments/iap/apple                 StoreKit 2 거래 JWS → 검증 → 지급
    POST /payments/iap/google                상품 ID + 구매 토큰 → Play API 조회 → 지급
    POST /payments/iap/apple/notifications   App Store Server Notifications V2 → 환불 회수
    POST /payments/iap/google/rtdn           Play RTDN(Pub/Sub push) → 환불 회수

지급 두 라우트는 회원 인증과 판매 스위치(`payment.iap_enabled`)를 본다. 결제 전
본인인증(`PAYMENT_ADULT_REQUIRED`)은 보지 않는다 — 스토어 계정·연령 등급이 맡고,
앱에는 성인 콘텐츠가 없다.

회수 두 라우트는 우리 JWT 없이 열려 있다. 애플은 **서명**으로, 구글은 **URL 의 비밀 토큰**
으로 인증한다. 판매 스위치가 꺼져 있어도 회수는 받는다 — 스위치를 내린 뒤에 들어온 환불도
회수해야 한다.

`/payments/{order_id}` 류 포트원 라우트와 경로가 겹치지 않는다(`iap/apple` 은 두 마디이고
포트원 라우트의 둘째 마디는 `complete`·`cancel` 뿐이다).
"""

from __future__ import annotations

import asyncio
import hmac
import logging
from functools import lru_cache
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_required_member_id
from app.api.schemas.payment_iap import (
    AppleIapRequest,
    AppleIapStatusResponse,
    AppleNotificationRequest,
    GoogleIapRequest,
    IapGrantResponse,
)
from app.config import get_settings
from app.db.session import get_db
from app.services.payment.iap import (
    PROVIDER_APPLE,
    PROVIDER_GOOGLE,
    IapError,
    IapInvalidPurchase,
    IapNotConfigured,
    IapPurchaseRevoked,
    IapUnknownProduct,
    grant_store_purchase,
    revoke_store_purchase,
)
from app.models.member.member import Member
from app.services import app_settings
from app.services.payment.iap.errors import IapPurchaseAccountMismatch
from app.services.payment.iap.apple import (
    CONSUMABLE,
    REVOKING_NOTIFICATION_TYPES,
    AppleVerifier,
    account_token_for,
)
from app.services.payment.iap.catalog import PLATFORM_ANDROID, ensure_enabled, package_for_product
from app.services.payment.iap.google import (
    GooglePlayClient,
    parse_rtdn,
    purchase_from_response,
    remember_rejection,
    remembered_rejection,
    token_source_for,
    voided_purchase,
)
from app.services.payment.iap.grant import existing_grant, google_token_key

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1/payments/iap", tags=["payments-iap"])


def _http_error(exc: IapError) -> HTTPException:
    return HTTPException(
        status_code=exc.status_code, detail={"code": exc.code, "message": exc.message}
    )


@lru_cache(maxsize=4)
def _apple_verifier(bundle_id: str, environment: str, app_apple_id: str) -> AppleVerifier:
    return AppleVerifier(
        bundle_id=bundle_id,
        environment=environment,
        app_apple_id=int(app_apple_id) if app_apple_id.isdigit() else None,
    )


def get_apple_verifier() -> AppleVerifier:
    settings = get_settings()
    if not settings.apple_iap_ready:
        raise _http_error(IapNotConfigured("애플 인앱결제가 설정되지 않았습니다."))
    return _apple_verifier(
        settings.apple_iap_bundle_id.strip(),
        settings.apple_iap_environment,
        settings.apple_iap_app_apple_id.strip(),
    )


def get_google_play_client() -> GooglePlayClient:
    settings = get_settings()
    if not settings.google_play_ready:
        raise _http_error(IapNotConfigured("구글 인앱결제가 설정되지 않았습니다."))
    try:
        source = token_source_for(settings.google_play_service_account_json)
    except IapNotConfigured as exc:
        logger.error("google play service account is invalid: %s", exc.message)
        raise _http_error(exc) from exc
    # 결제 건수가 적어 요청마다 연결을 연다. 포트원 풀은 빌리지 않는다(결제사와 묶이지 않게).
    return GooglePlayClient(
        package_name=settings.google_play_package_name.strip(),
        token_source=source,
    )


async def require_apple_member(
    db: AsyncSession = Depends(get_db),
    member_id: int = Depends(get_required_member_id),
) -> int:
    member = await db.get(Member, member_id)
    if member is None or member.status != "active":
        raise HTTPException(
            status_code=403,
            detail={"code": "IAP_MEMBER_REQUIRED", "message": "회원 로그인 후 구매해 주세요."},
        )
    return member_id


@router.get("/apple/status", response_model=AppleIapStatusResponse)
async def apple_status(
    response: Response,
    db: AsyncSession = Depends(get_db),
    member_id: int = Depends(require_apple_member),
):
    """구매 전에 서버 검증 설정과 현재 회원의 appAccountToken을 확인한다."""
    response.headers["Cache-Control"] = "no-store"
    return AppleIapStatusResponse(
        enabled=bool(await app_settings.get(db, app_settings.IAP_ENABLED)),
        configured=get_settings().apple_iap_ready,
        app_account_token=account_token_for(member_id),
    )


@router.post("/apple", response_model=IapGrantResponse)
async def apple_purchase(
    body: AppleIapRequest,
    db: AsyncSession = Depends(get_db),
    member_id: int = Depends(require_apple_member),
    verifier: AppleVerifier = Depends(get_apple_verifier),
):
    """앱이 `Transaction.finish()` **전에** 부른다. 성공 응답(200)을 받으면 finish 한다."""
    try:
        # 서명 검증은 CPU 작업이다. 이벤트 루프를 막지 않게 스레드로 보낸다.
        transaction = await asyncio.to_thread(
            verifier.verify_transaction, body.signed_transaction
        )
        if transaction.transaction_type != CONSUMABLE:
            raise IapInvalidPurchase("소모성 상품이 아닙니다.")
        if transaction.revoked:
            raise IapPurchaseRevoked("환불되었거나 취소된 구매입니다.")
        # 새 빌드는 appAccountToken을 보낸다. 기존 미완료 거래에는 토큰이 없어 호환을 유지한다.
        signed_account = transaction.purchase.raw.get("appAccountToken")
        if signed_account is not None:
            try:
                matches = UUID(str(signed_account)) == account_token_for(member_id)
            except ValueError:
                matches = False
            if not matches:
                raise IapPurchaseAccountMismatch("구매한 계정으로 로그인해 주세요.")
        # 지급 직후 응답을 잃은 거래는 판매 중지 뒤에도 finish할 수 있다.
        result = await existing_grant(
            db,
            provider=PROVIDER_APPLE,
            transaction_key=transaction.purchase.transaction_key,
            member_id=member_id,
        )
        if result is None:
            await ensure_enabled(db)
            result = await grant_store_purchase(
                db, member_id=member_id, purchase=transaction.purchase
            )
    except IapError as exc:
        raise _http_error(exc) from exc
    return IapGrantResponse(
        status=result.status, credits_granted=result.credits_granted, balance=result.balance
    )


@router.post("/google", response_model=IapGrantResponse)
async def google_purchase(
    body: GoogleIapRequest,
    db: AsyncSession = Depends(get_db),
    member_id: int = Depends(get_required_member_id),
    client: GooglePlayClient = Depends(get_google_play_client),
):
    """앱이 `consumeAsync` **전에** 부른다. 성공 응답(200)을 받은 뒤에 소비한다.

    서버는 소비·확인(acknowledge)을 하지 않는다(`services/payment/iap/google.py`).

    앱이 다시 보내도 결과가 바뀌지 않는 거절(400 `INVALID_PURCHASE`·`UNKNOWN_PRODUCT`,
    409 `PURCHASE_REVOKED`·`PURCHASE_ALREADY_USED`)과 나중에 다시 보내야 하는 실패
    (409 `PURCHASE_PENDING`, 502, 503)를 코드로 가른다. 영구 거절은 10분 동안 기억해
    같은 토큰으로 Play API 를 다시 부르지 않는다.
    """
    try:
        await ensure_enabled(db)
        token_key = google_token_key(body.purchase_token)
        # 이미 지급한 토큰은 구글에 다시 묻지 않는다(앱은 소비 전까지 같은 토큰을 보낸다).
        result = await existing_grant(
            db, provider=PROVIDER_GOOGLE, transaction_key=token_key, member_id=member_id
        )
        if result is None:
            # 모르는 상품이면 구글에 묻기 전에 끊는다.
            if await package_for_product(db, PLATFORM_ANDROID, body.product_id) is None:
                raise IapUnknownProduct("판매하지 않는 상품입니다.")
            rejected = remembered_rejection(token_key)
            if rejected is not None:
                raise rejected
            await db.commit()  # 외부 호출 동안 트랜잭션을 잡고 있지 않는다.
            try:
                response = await client.get_product_purchase(
                    body.product_id, body.purchase_token
                )
                purchase = purchase_from_response(
                    product_id=body.product_id, purchase_token=body.purchase_token, body=response
                )
            except IapError as exc:
                remember_rejection(token_key, exc)
                raise
            result = await grant_store_purchase(db, member_id=member_id, purchase=purchase)
    except IapError as exc:
        raise _http_error(exc) from exc
    return IapGrantResponse(
        status=result.status, credits_granted=result.credits_granted, balance=result.balance
    )


@router.post("/apple/notifications", status_code=200)
async def apple_notifications(
    body: AppleNotificationRequest,
    db: AsyncSession = Depends(get_db),
    verifier: AppleVerifier = Depends(get_apple_verifier),
):
    """App Store Server Notifications V2. 2xx 가 아니면 애플이 다시 보낸다.

    검증에 실패한 알림은 400 으로 돌려보낸다(위조 가능성). 회수 대상이 아닌 알림은
    받기만 하고 200 이다.
    """
    try:
        notification = await asyncio.to_thread(
            verifier.verify_notification, body.signedPayload
        )
    except IapError as exc:
        raise _http_error(exc) from exc

    if (
        notification.notification_type not in REVOKING_NOTIFICATION_TYPES
        or notification.transaction is None
    ):
        logger.info(
            "apple notification ignored type=%s subtype=%s env=%s",
            notification.notification_type,
            notification.subtype,
            notification.environment,
        )
        return Response(status_code=200)

    purchase = notification.transaction.purchase
    outcome = await revoke_store_purchase(
        db,
        provider=PROVIDER_APPLE,
        transaction_key=purchase.transaction_key,
        reason=f"App Store {notification.notification_type}",
        tombstone=purchase,
    )
    logger.info(
        "apple notification %s transaction=%s env=%s -> %s",
        notification.notification_type,
        purchase.transaction_key,
        notification.environment,
        outcome,
    )
    return Response(status_code=200)


@router.post("/google/rtdn", status_code=200)
async def google_rtdn(
    request: Request,
    token: str = Query(default=""),
    db: AsyncSession = Depends(get_db),
):
    """Play RTDN 의 Pub/Sub push. 구독 URL 에 `?token=<GOOGLE_RTDN_TOKEN>` 을 붙여 등록한다.

    2xx 가 아니면 Pub/Sub 가 다시 보낸다. 모양이 틀린 메시지는 다시 받아도 틀리므로
    200 으로 버린다(로그만).
    """
    settings = get_settings()
    expected = settings.google_rtdn_token.strip()
    if not expected:
        raise _http_error(IapNotConfigured("구글 RTDN 이 설정되지 않았습니다."))
    if not hmac.compare_digest(token.encode(), expected.encode()):
        raise HTTPException(status_code=401, detail="토큰이 맞지 않습니다.")

    try:
        envelope = await request.json()
        package_name, notification = parse_rtdn(envelope if isinstance(envelope, dict) else {})
    except ValueError:
        logger.warning("google rtdn: unreadable message")
        return Response(status_code=200)

    configured = settings.google_play_package_name.strip()
    if configured and package_name != configured:
        logger.warning("google rtdn for another package %s", package_name)
        return Response(status_code=200)

    voided = voided_purchase(notification)
    if voided is None:
        logger.info("google rtdn ignored keys=%s", sorted(notification))
        return Response(status_code=200)

    outcome = await revoke_store_purchase(
        db,
        provider=PROVIDER_GOOGLE,
        transaction_key=google_token_key(voided.purchase_token),
        reason="Google Play 환불·취소(voided)",
    )
    logger.info("google rtdn voided order=%s -> %s", voided.order_id, outcome)
    return Response(status_code=200)
