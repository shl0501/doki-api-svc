"""스토어 거래를 받아 지급하는 입구 (ADR-0031). 입구 규칙은 두 스토어가 이 파일 하나를 지난다.

규칙과 순서:

1. 지급은 정회원만 받는다. 게스트·탈퇴 회원은 403 `IAP_MEMBER_REQUIRED`.
2. 스토어가 거래를 확인한다. 애플은 서명 검증(오프라인), 구글은 Play API 조회다.
3. 스토어가 기록한 구매 회원이 있으면 요청한 회원과 같아야 한다. 애플은
   `appAccountToken`, 구글은 `obfuscatedExternalAccountId` 다. 없는 거래(옛 빌드·회원 id
   없이 연 결제창)는 호환을 위해 통과시킨다.
4. 이미 지급한 거래는 판매 스위치와 상관없이 `already_granted` 다. 앱이 그 응답을 받아야
   거래를 끝낸다(애플 finish·구글 consume). 끝내지 못한 구글 구매는 3일 뒤 자동 환불된다.
5. 처음 보는 거래만 판매 스위치(`payment.iap_enabled`)를 본 뒤 지급한다.

스토어마다 다른 것은 2번의 확인 방법과 3번의 계정 표시 형식뿐이다.
"""

from __future__ import annotations

import asyncio
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.models.member.member import Member
from app.services.payment.iap.apple import CONSUMABLE, AppleVerifier, account_token_for
from app.services.payment.iap.catalog import PLATFORM_ANDROID, ensure_enabled, package_for_product
from app.services.payment.iap.errors import (
    IapError,
    IapInvalidPurchase,
    IapMemberRequired,
    IapPurchaseAccountMismatch,
    IapPurchaseRevoked,
    IapUnknownProduct,
)
from app.services.payment.iap.google import (
    GooglePlayClient,
    account_id_for,
    attach_order,
    purchase_from_response,
    remember_rejection,
    remembered_rejection,
)
from app.services.payment.iap.grant import (
    PROVIDER_APPLE,
    PROVIDER_GOOGLE,
    GrantResult,
    StorePurchase,
    existing_grant,
    google_token_key,
    grant_store_purchase,
)


async def require_purchasing_member(db: AsyncSession, member_id: int) -> None:
    member = await db.get(Member, member_id)
    if member is None or member.status != "active":
        raise IapMemberRequired("회원 로그인 후 구매해 주세요.")


def _account_matches(purchase: StorePurchase, member_id: int) -> bool:
    if purchase.provider == PROVIDER_APPLE:
        signed = purchase.raw.get("appAccountToken")
        if signed is None:
            return True
        try:
            return UUID(str(signed)) == account_token_for(member_id)
        except ValueError:
            return False
    if purchase.provider == PROVIDER_GOOGLE:
        signed = purchase.raw.get("obfuscatedExternalAccountId")
        return not signed or str(signed) == account_id_for(member_id)
    return False


async def _granted_or_open(
    db: AsyncSession, *, provider: str, transaction_key: str, member_id: int
) -> GrantResult | None:
    """규칙 4·5: 이미 지급했으면 그 결과, 처음이면 판매 스위치를 확인하고 None."""
    result = await existing_grant(
        db, provider=provider, transaction_key=transaction_key, member_id=member_id
    )
    if result is None:
        await ensure_enabled(db)
    return result


async def _accept(db: AsyncSession, *, member_id: int, purchase: StorePurchase) -> GrantResult:
    """스토어 확인이 끝난 거래에 규칙 3~5 를 적용하고 지급한다."""
    if not _account_matches(purchase, member_id):
        raise IapPurchaseAccountMismatch("구매한 계정으로 로그인해 주세요.")
    result = await _granted_or_open(
        db,
        provider=purchase.provider,
        transaction_key=purchase.transaction_key,
        member_id=member_id,
    )
    if result is not None:
        return result
    return await grant_store_purchase(db, member_id=member_id, purchase=purchase)


async def accept_apple_purchase(
    db: AsyncSession, verifier: AppleVerifier, *, member_id: int, signed_transaction: str
) -> GrantResult:
    """앱이 `Transaction.finish()` 전에 보낸 거래 JWS 를 확인하고 지급한다. 커밋까지 한다."""
    await require_purchasing_member(db, member_id)
    # 서명 검증은 CPU 작업이다. 이벤트 루프를 막지 않게 스레드로 보낸다.
    transaction = await asyncio.to_thread(verifier.verify_transaction, signed_transaction)
    if transaction.transaction_type != CONSUMABLE:
        raise IapInvalidPurchase("소모성 상품이 아닙니다.")
    if transaction.revoked:
        raise IapPurchaseRevoked("환불되었거나 취소된 구매입니다.")
    return await _accept(db, member_id=member_id, purchase=transaction.purchase)


async def accept_google_purchase(
    db: AsyncSession,
    client: GooglePlayClient,
    *,
    member_id: int,
    product_id: str,
    purchase_token: str,
) -> GrantResult:
    """앱이 `consumeAsync` 전에 보낸 구매 토큰을 Play 에 묻고 지급한다. 커밋까지 한다.

    토큰만으로 거래 키를 알 수 있으므로 규칙 4·5 를 구글에 묻기 **전에** 먼저 본다 — 앱은
    소비 전까지 같은 토큰을 다시 보내고, 이미 지급한 토큰은 구글에 다시 묻지 않는다.
    영구 거절은 토큰 단위로 10분 기억한다. 계정 불일치는 요청한 회원에 따른 거절이라
    기억하지 않는다(진짜 주인의 다음 요청을 막지 않게).
    """
    await require_purchasing_member(db, member_id)
    token_key = google_token_key(purchase_token)
    result = await _granted_or_open(
        db, provider=PROVIDER_GOOGLE, transaction_key=token_key, member_id=member_id
    )
    if result is not None:
        return result
    # 모르는 상품이면 구글에 묻기 전에 끊는다.
    if await package_for_product(db, PLATFORM_ANDROID, product_id) is None:
        raise IapUnknownProduct("판매하지 않는 상품입니다.")
    rejected = remembered_rejection(token_key)
    if rejected is not None:
        raise rejected
    await db.commit()  # 외부 호출 동안 트랜잭션을 잡고 있지 않는다.
    try:
        response = await client.get_product_purchase(product_id, purchase_token)
        purchase = purchase_from_response(
            product_id=product_id, purchase_token=purchase_token, body=response
        )
    except IapError as exc:
        remember_rejection(token_key, exc)
        raise
    purchase = await attach_order(client, purchase)
    return await _accept(db, member_id=member_id, purchase=purchase)
