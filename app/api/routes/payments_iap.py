"""앱 인앱결제(애플·구글) 라우트 (ADR-0031).

    POST /payments/iap/apple                 StoreKit 2 거래 JWS → 검증 → 지급
    POST /payments/iap/google                상품 ID + 구매 토큰 → Play API 조회 → 지급
    POST /payments/iap/apple/notifications   App Store Server Notifications V2 → 환불 회수
    POST /payments/iap/google/rtdn           Play RTDN(Pub/Sub push) → 환불 회수

지급 두 라우트의 입구 규칙(정회원·스토어가 기록한 구매 회원과 일치·이미 지급한 거래는
판매 스위치(`payment.iap_enabled`)보다 먼저)은 `services/payment/iap/purchase.py` 하나에 있다. 결제 전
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
import json
import logging
from functools import lru_cache

from fastapi import APIRouter, Depends, Query, Request, Response
from sqlalchemy.ext.asyncio import AsyncSession

from app.services.payment.iap.errors import RtdnTokenInvalid
from app.services.payment.unprocessed_callback import (
    SOURCE_APPLE,
    SOURCE_GOOGLE_RTDN,
    run_callback,
)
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
    IapNotConfigured,
    revoke_store_purchase,
)
from app.services import app_settings
from app.services.payment.iap.apple import (
    REVOKING_NOTIFICATION_TYPES,
    AppleNotification,
    AppleVerifier,
    account_token_for,
)
from app.services.payment.iap.purchase import (
    accept_apple_purchase,
    accept_google_purchase,
    require_purchasing_member,
)
from app.services.payment.iap.google import (
    GooglePlayClient,
    parse_rtdn,
    token_source_for,
    voided_purchase,
)
from app.services.payment.iap.grant import google_token_key

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1/payments/iap", tags=["payments-iap"])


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
        raise IapNotConfigured("애플 인앱결제가 설정되지 않았습니다.")
    return _apple_verifier(
        settings.apple_iap_bundle_id.strip(),
        settings.apple_iap_environment,
        settings.apple_iap_app_apple_id.strip(),
    )


def get_google_play_client() -> GooglePlayClient:
    settings = get_settings()
    if not settings.google_play_ready:
        raise IapNotConfigured("구글 인앱결제가 설정되지 않았습니다.")
    try:
        source = token_source_for(settings.google_play_service_account_json)
    except IapNotConfigured as exc:
        logger.error("google play service account is invalid: %s", exc.message)
        raise
    # 결제 건수가 적어 요청마다 연결을 연다. 포트원 풀은 빌리지 않는다(결제사와 묶이지 않게).
    return GooglePlayClient(
        package_name=settings.google_play_package_name.strip(),
        token_source=source,
    )


async def require_iap_member(
    db: AsyncSession = Depends(get_db),
    member_id: int = Depends(get_required_member_id),
) -> int:
    await require_purchasing_member(db, member_id)
    return member_id


@router.get("/apple/status", response_model=AppleIapStatusResponse)
async def apple_status(
    response: Response,
    db: AsyncSession = Depends(get_db),
    member_id: int = Depends(require_iap_member),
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
    member_id: int = Depends(get_required_member_id),
    verifier: AppleVerifier = Depends(get_apple_verifier),
):
    """앱이 `Transaction.finish()` **전에** 부른다. 성공 응답(200)을 받으면 finish 한다.

    입구 규칙(정회원·계정 일치·이미 지급한 거래 먼저·판매 스위치)은
    `services/payment/iap/purchase.py` 하나가 두 스토어에 똑같이 건다.
    """
    result = await accept_apple_purchase(
        db, verifier, member_id=member_id, signed_transaction=body.signed_transaction
    )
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
    (409 `PURCHASE_PENDING`, 502, 503)를 코드로 가른다. 403 `IAP_MEMBER_REQUIRED`·
    409 `PURCHASE_ACCOUNT_MISMATCH` 는 회원에 따른 거절이라 다른 회원으로 로그인하면
    지급될 수 있다 — 앱은 소비하지 않고 둔다.
    """
    result = await accept_google_purchase(
        db,
        client,
        member_id=member_id,
        product_id=body.product_id,
        purchase_token=body.purchase_token,
    )
    return IapGrantResponse(
        status=result.status, credits_granted=result.credits_granted, balance=result.balance
    )


async def verified_apple_notification(
    body: AppleNotificationRequest,
    verifier: AppleVerifier = Depends(get_apple_verifier),
) -> AppleNotification:
    """애플 서명(JWS)을 확인하고 풀어 낸 알림을 낸다. 검증 실패는 400(위조 가능성)."""
    return await asyncio.to_thread(verifier.verify_notification, body.signedPayload)


def require_google_rtdn_token(token: str = Query(default="")) -> None:
    """구독 URL 의 `?token=` 을 `GOOGLE_RTDN_TOKEN` 과 대조한다. 설정이 없으면 닫는다."""
    expected = get_settings().google_rtdn_token.strip()
    if not expected:
        raise IapNotConfigured("구글 RTDN 이 설정되지 않았습니다.")
    if not hmac.compare_digest(token.encode(), expected.encode()):
        raise RtdnTokenInvalid()


@router.post("/apple/notifications", status_code=200)
async def apple_notifications(
    request: Request,
    notification: AppleNotification = Depends(verified_apple_notification),
    db: AsyncSession = Depends(get_db),
):
    """App Store Server Notifications V2. 2xx 가 아니면 애플이 다시 보낸다.

    서명은 의존성이 먼저 확인한다(실패는 400). 회수 대상이 아닌 알림은 받기만 하고 200 이다.
    서명을 통과한 뒤의 실패는 콜백 규칙을 따른다(ADR-0035 X10): 다시 받아도 같은 실패는
    「처리 못 한 알림」 행 + 200, 그 밖의 실패는 5xx.
    """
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
    outcome = await run_callback(
        db,
        lambda: revoke_store_purchase(
            db,
            provider=PROVIDER_APPLE,
            transaction_key=purchase.transaction_key,
            reason=f"App Store {notification.notification_type}",
            tombstone=purchase,
        ),
        source=SOURCE_APPLE,
        external_id=notification.notification_uuid or purchase.transaction_key,
        event_type=notification.notification_type,
        payload=(await request.body()).decode("utf-8", "replace"),
    )
    logger.info(
        "apple notification %s transaction=%s env=%s -> %s",
        notification.notification_type,
        purchase.transaction_key,
        notification.environment,
        outcome,
    )
    return Response(status_code=200)


@router.post(
    "/google/rtdn", status_code=200, dependencies=[Depends(require_google_rtdn_token)]
)
async def google_rtdn(
    request: Request,
    db: AsyncSession = Depends(get_db),
):
    """Play RTDN 의 Pub/Sub push. 구독 URL 에 `?token=<GOOGLE_RTDN_TOKEN>` 을 붙여 등록한다.

    토큰은 의존성이 먼저 확인한다. 2xx 가 아니면 Pub/Sub 가 다시 보낸다. 모양이 틀린
    메시지는 다시 받아도 틀리므로 200 으로 버린다(로그만). 토큰을 통과한 뒤의 실패는 콜백
    규칙을 따른다(ADR-0035 X10): 다시 받아도 같은 실패(등록 안 된 상품·계정 불일치·다른 구독의
    주문 등)는 「처리 못 한 알림」 행 + 200, 다시 받으면 달라질 수 있는 실패(설정 없음·스토어
    조회 실패·DB 오류)는 5xx.
    """
    settings = get_settings()
    raw = await request.body()
    read = _read_rtdn(raw)
    if read is None:
        logger.warning("google rtdn: unreadable message")
        return Response(status_code=200)
    envelope, package_name, notification = read

    configured = settings.google_play_package_name.strip()
    if configured and package_name != configured:
        logger.warning("google rtdn for another package %s", package_name)
        return Response(status_code=200)

    message = envelope.get("message")
    message_id = str((message or {}).get("messageId") or (message or {}).get("message_id") or "")
    event_type = next(
        (key for key in sorted(notification) if key.endswith("Notification")), None
    )
    outcome = await run_callback(
        db,
        lambda: _apply_rtdn(db, notification),
        source=SOURCE_GOOGLE_RTDN,
        external_id=message_id,
        event_type=event_type,
        payload=raw.decode("utf-8", "replace"),
    )
    logger.info("google rtdn message=%s type=%s -> %s", message_id, event_type, outcome)
    return Response(status_code=200)


def _read_rtdn(raw: bytes) -> tuple[dict, str, dict] | None:
    """Pub/Sub 본문 → (봉투, packageName, 알림). 모양이 틀리면 None(다시 받아도 틀리다)."""
    try:
        envelope = json.loads(raw)
        envelope = envelope if isinstance(envelope, dict) else {}
        package_name, notification = parse_rtdn(envelope)
    except ValueError:
        return None
    return envelope, package_name, notification


async def _apply_rtdn(db: AsyncSession, notification: dict) -> str:
    """RTDN 한 건을 반영하고 무슨 일을 했는지 한 단어로 낸다."""
    subscription = notification.get("subscriptionNotification")
    voided_data = notification.get("voidedPurchaseNotification")
    # 구독 두 갈래는 판매 입구 스위치를 보지 않는다 — 결제된 구독의 갱신·환불은 스위치를
    # 내려도 처리한다(내리면 환불을 503 으로 돌려 재전송 기간 뒤 잃는다).
    if isinstance(subscription, dict) and subscription.get("purchaseToken"):
        from app.services.payment.iap.subscriptions import sync_subscription

        await sync_subscription(
            db, get_google_play_client(), purchase_token=subscription["purchaseToken"]
        )
        return "subscription-synced"
    if isinstance(voided_data, dict) and voided_data.get("productType") == 1:
        from app.services.payment.iap.subscriptions import (
            sync_subscription,
            void_subscription_order,
        )

        if voided_data.get("purchaseToken") and voided_data.get("orderId"):
            if voided_data.get("refundType") == 1:
                await void_subscription_order(
                    db,
                    purchase_token=voided_data["purchaseToken"],
                    order_id=voided_data["orderId"],
                )
            await sync_subscription(
                db, get_google_play_client(), purchase_token=voided_data["purchaseToken"]
            )
        return "subscription-voided"

    voided = voided_purchase(notification)
    if voided is None:
        logger.info("google rtdn ignored keys=%s", sorted(notification))
        return "ignored"

    outcome = await revoke_store_purchase(
        db,
        provider=PROVIDER_GOOGLE,
        transaction_key=google_token_key(voided.purchase_token),
        reason="Google Play 환불·취소(voided)",
    )
    logger.info("google rtdn voided order=%s -> %s", voided.order_id, outcome)
    return str(outcome)
