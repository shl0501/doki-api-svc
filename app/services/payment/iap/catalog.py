"""스토어 상품 ID ↔ 크레딧 패키지, 그리고 요청이 어느 앱에서 왔는지."""

from __future__ import annotations

from typing import Mapping

from sqlalchemy.ext.asyncio import AsyncSession

from app.models.credit.credit_package import CreditPackage
from app.services import app_settings
from app.services.client_platform import PLATFORM_WEB
from app.services.payment.iap.errors import IapDisabled
from app.services.payment.orders import get_package

PLATFORM_IOS = "ios"
PLATFORM_ANDROID = "android"


def store_platform(headers: Mapping[str, str]) -> str | None:
    """앱 요청이면 `ios`·`android`, 웹이거나 알 수 없으면 None.

    앱은 `X-Client-Platform: ios|android` 를 보낸다(웹만 `web`). 이 값은 `client_is_web`
    축과 겹치지 않는다 — `ios`·`android` 는 웹이 아니므로 성인 콘텐츠 차단은 그대로다.
    헤더를 아직 보내지 않는 빌드를 위해 기본 HTTP 클라이언트의 User-Agent 로 한 번 더
    가린다(iOS URLSession 은 `CFNetwork`·`Darwin`, 안드로이드는 `okhttp`·`Dalvik`).
    """
    declared = (headers.get("x-client-platform") or "").strip().lower()
    if declared == PLATFORM_WEB:
        return None
    if declared in (PLATFORM_IOS, PLATFORM_ANDROID):
        return declared
    agent = (headers.get("user-agent") or "").lower()
    if "cfnetwork" in agent or "darwin" in agent:
        return PLATFORM_IOS
    if "okhttp" in agent or "dalvik" in agent:
        return PLATFORM_ANDROID
    return None


async def product_ids_for(db: AsyncSession, platform: str) -> dict[int, str]:
    """화면용(패키지 목록). 담아 둔 값을 쓴다."""
    return (await app_settings.get(db, app_settings.IAP_PRODUCTS)).get(platform, {})


async def package_for_product(
    db: AsyncSession, platform: str, product_id: str
) -> CreditPackage | None:
    """지급용. 지금 트랜잭션에서 매핑을 읽는다.

    **패키지의 판매 여부(가격 > 0)는 보지 않는다.** 스토어는 이미 돈을 받았다 — 우리가
    목록에서 내린 패키지라도 매핑이 살아 있으면 산 만큼 준다. 팔지 않으려면 스토어에서
    상품을 내리고 매핑에서 뺀다.
    """
    mapping = (
        await app_settings.read_in_transaction(db, app_settings.IAP_PRODUCTS)
    ).get(platform, {})
    for package_id, mapped in mapping.items():
        if mapped == product_id:
            package = await get_package(db, package_id)
            if package is None or int(package.paid_credit or 0) + int(
                package.bonus_credit or 0
            ) <= 0:
                return None
            return package
    return None


async def ensure_enabled(db: AsyncSession) -> None:
    if not await app_settings.get(db, app_settings.IAP_ENABLED):
        raise IapDisabled("인앱결제를 준비 중입니다.")
