"""회원 본인인증 결과와 캐릭터 이용 등급을 결합한 콘텐츠 접근 정책.

성인 등급(ADULT)을 보려면 두 가지가 **모두** 필요하다.

1. 본인인증을 마친 성인일 것 — 미성년 차단. `viewer_is_adult`.
2. 웹 클라이언트일 것 — 앱 스토어 정책(1.1.4) 차단. `client_is_web`.

앱(iOS·AND)은 성인인증을 마친 회원에게도 성인 콘텐츠를 내보내지 않는다. 성인
콘텐츠는 웹에서만 판다. 목록 필터를 만들 때는 두 조건을 합친 `viewer_sees_adult`
를 쓴다 — `viewer_is_adult` 를 직접 쓰면 플랫폼 축이 빠진다.
"""

from __future__ import annotations

from sqlalchemy import ColumnElement, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import InstrumentedAttribute

from app.config import get_settings
from app.models.character.character import Character
from app.models.credit.product import Product, ProductShorts
from app.models.shorts.shorts import Shorts
from app.services.client_platform import client_is_web
from app.services.identity import get_identity, is_adult


AUDIENCE_ALL = "ALL"
AUDIENCE_ADULT = "ADULT"

IDENTITY_VERIFICATION_REQUIRED = "IDENTITY_VERIFICATION_REQUIRED"
ADULT_REQUIRED = "ADULT_REQUIRED"
PLATFORM_RESTRICTED = "PLATFORM_RESTRICTED"


class ContentAccessDenied(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message

    def __str__(self) -> str:
        return self.message


async def viewer_is_adult(db: AsyncSession, member_id: int | None) -> bool:
    """인증된 성인만 True. 익명·미인증·생년월일 불명·미성년은 fail closed."""
    if member_id is None:
        return False
    identity = await get_identity(db, member_id)
    return bool(
        identity is not None
        and identity.verified_at is not None
        and is_adult(identity)
    )


async def viewer_sees_adult(db: AsyncSession, member_id: int | None) -> bool:
    """목록 필터용 — 성인 콘텐츠를 받아도 되는 요청인가. 웹 + 인증된 성인만 True."""
    if not client_is_web():
        return False
    return await viewer_is_adult(db, member_id)


def viewer_lists_adult() -> bool:
    """탐색·목록 노출용 — 웹은 인증 전에도 성인 항목을 내려 준다.

    웹 클라이언트가 `audience_rating` 을 보고 흐림(모자이크) + 성인인증 안내를
    그리기 위한 축이다. 앱은 스토어 정책(1.1.4)상 목록에서도 숨긴다.
    노출까지만이다 — 재생·좋아요·통화 같은 소비는 여전히
    `require_audience_access` 가 인증 성인을 요구한다.
    """
    return client_is_web()


def hidden_from_client(
    audience_rating: str | None, action_category: str | None = None
) -> bool:
    """앱 응답에서 **항목 자체를 빼야** 하는가 — 웹이 아닌 요청에서 성인 등급이거나
    `private`(스페셜) 분류인 특별행동.

    잠금(`platform_restricted`)으로 내려 보내면 앱이 19+ 배지를 단 카드를 그린다.
    스토어 심사(Google Play·App Store 1.1.4)는 그 흔적도 성인 콘텐츠 노출로 본다 —
    앱에는 목록에서 아예 빼서 보낸다. `private` 분류는 등급과 무관하게 수위가 가장 높은
    묶음이라 함께 뺀다. 웹은 그대로 받는다. 앱에 다시 보내려면 여기만 고친다(앱 빌드 불필요).
    """
    # 지역 import — `app.services.character` 패키지가 이 모듈을 다시 import 해서
    # 모듈 첫머리에 두면 순환 import 로 서버가 뜨지 않는다(2026-10-07 배포 실패).
    from app.services.character.action_category import (
        PRIVATE_ACTION_CATEGORY,
        resolve_action_category,
    )

    if viewer_lists_adult():
        return False
    if audience_rating == AUDIENCE_ADULT:
        return True
    return (
        action_category is not None
        and resolve_action_category(action_category) == PRIVATE_ACTION_CATEGORY
    )


def locked_photo_url(url: str | None, *, locked: bool) -> str | None:
    """잠긴(유료) 채팅 사진의 원본 주소 — 앱에는 주지 않는다.

    웹은 원본을 받아 화면에서 흐린다(제품 결정, 웹 동작 유지). 앱은 잠긴 사진을 팔
    길이 없고(스토어 결제 미연동), 원본이 응답에 실리면 심사 도구·프록시로 그대로
    보인다. 그래서 앱 요청에는 잠긴 사진의 `url` 을 비운다 — iOS 는 자리 표시 + 자물쇠,
    Android 는 잠긴 사진을 대화에서 뺀다. 풀린 사진은 그대로 준다.
    """
    if locked and not client_is_web():
        return None
    return url


async def require_audience_access(
    db: AsyncSession, *, audience_rating: str, member_id: int | None
) -> None:
    """영상처럼 캐릭터와 별도 등급을 가진 자산의 성인 접근을 검사한다."""
    if audience_rating != AUDIENCE_ADULT:
        return
    if not client_is_web():
        host = get_settings().web_host
        where = f"웹({host})" if host else "웹"
        raise ContentAccessDenied(
            PLATFORM_RESTRICTED,
            f"이 콘텐츠는 {where}에서만 이용할 수 있습니다.",
        )
    if member_id is None:
        raise ContentAccessDenied(
            IDENTITY_VERIFICATION_REQUIRED,
            "성인 콘텐츠를 이용하려면 로그인 후 본인인증이 필요합니다.",
        )
    identity = await get_identity(db, member_id)
    if identity is None or identity.verified_at is None:
        raise ContentAccessDenied(
            IDENTITY_VERIFICATION_REQUIRED,
            "성인 콘텐츠를 이용하려면 본인인증이 필요합니다.",
        )
    if not is_adult(identity):
        raise ContentAccessDenied(
            ADULT_REQUIRED,
            "미성년 회원은 성인 콘텐츠를 이용할 수 없습니다.",
        )


async def audience_lock_reason(
    db: AsyncSession, *, audience_rating: str, member_id: int | None
) -> str | None:
    try:
        await require_audience_access(
            db, audience_rating=audience_rating, member_id=member_id
        )
    except ContentAccessDenied as exc:
        if exc.code == PLATFORM_RESTRICTED:
            return "platform_restricted"
        return (
            "identity_verification_required"
            if exc.code == IDENTITY_VERIFICATION_REQUIRED
            else "adult_required"
        )
    return None


def audience_filter(*, adult: bool) -> ColumnElement[bool]:
    """목록 쿼리에 붙이는 등급 조건. 성인은 두 등급을 모두 볼 수 있다."""
    return (
        Character.audience_rating.in_((AUDIENCE_ALL, AUDIENCE_ADULT))
        if adult
        else Character.audience_rating == AUDIENCE_ALL
    )


def item_audience_filter(
    column: InstrumentedAttribute[str], *, adult: bool
) -> ColumnElement[bool]:
    """쇼츠·게시글처럼 **항목 단위** 등급을 가진 테이블의 목록 조건.

    캐릭터는 전체 이용가인데 몇 편만 성인용인 경우를 거른다(예: 이서연의 일부
    게시물). 캐릭터 단위 `audience_filter` 와 겹쳐 걸어야 한다 — 이 조건은
    캐릭터 등급을 보지 않는다.
    """
    return (
        column.in_((AUDIENCE_ALL, AUDIENCE_ADULT))
        if adult
        else column == AUDIENCE_ALL
    )


async def require_character_access(
    db: AsyncSession,
    *,
    character_id: int,
    member_id: int | None,
) -> Character | None:
    """캐릭터가 없으면 None, 있되 성인 등급을 못 보면 이유가 있는 거절을 낸다."""
    character = await db.get(Character, character_id)
    if character is None:
        return None
    if character.audience_rating != AUDIENCE_ADULT:
        return character

    await require_audience_access(
        db, audience_rating=character.audience_rating, member_id=member_id
    )
    return character


async def require_character_ref_access(
    db: AsyncSession,
    *,
    character_ref: str,
    member_id: int | None,
) -> Character | None:
    """숫자 id 또는 handle을 받는 채팅 경로용 접근 검사."""
    identity = (
        Character.id == int(character_ref)
        if character_ref.isdigit()
        else Character.handle == character_ref
    )
    character = await db.scalar(select(Character).where(identity))
    if character is None:
        return None
    return await require_character_access(
        db, character_id=character.id, member_id=member_id
    )


async def require_product_access(
    db: AsyncSession, *, product_id: int, member_id: int
) -> Product | None:
    """상품에 묶인 콘텐츠 중 하나라도 ADULT면 성인만 구매할 수 있다."""
    product = await db.get(Product, product_id)
    if product is None:
        return None
    adult_character_id = await db.scalar(
        select(Character.id)
        .join(Shorts, Shorts.character_id == Character.id)
        .join(ProductShorts, ProductShorts.shorts_id == Shorts.id)
        .where(
            ProductShorts.product_id == product_id,
            # 캐릭터가 성인용이든, 전체 이용가 캐릭터의 성인용 편이든 같다.
            (Character.audience_rating == AUDIENCE_ADULT)
            | (Shorts.audience_rating == AUDIENCE_ADULT),
        )
        .limit(1)
    )
    if adult_character_id is not None:
        await require_audience_access(
            db, audience_rating=AUDIENCE_ADULT, member_id=member_id
        )
    return product
