"""회원 본인인증 결과와 캐릭터 이용 등급을 결합한 콘텐츠 접근 정책."""

from __future__ import annotations

from sqlalchemy import ColumnElement, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.character.character import Character
from app.models.credit.product import Product, ProductShorts
from app.models.shorts.shorts import Shorts
from app.services.identity import get_identity, is_adult


AUDIENCE_ALL = "ALL"
AUDIENCE_ADULT = "ADULT"

IDENTITY_VERIFICATION_REQUIRED = "IDENTITY_VERIFICATION_REQUIRED"
ADULT_REQUIRED = "ADULT_REQUIRED"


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


def audience_filter(*, adult: bool) -> ColumnElement[bool]:
    """목록 쿼리에 붙이는 등급 조건. 성인은 두 등급을 모두 볼 수 있다."""
    return (
        Character.audience_rating.in_((AUDIENCE_ALL, AUDIENCE_ADULT))
        if adult
        else Character.audience_rating == AUDIENCE_ALL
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
            Character.audience_rating == AUDIENCE_ADULT,
        )
        .limit(1)
    )
    if adult_character_id is not None:
        await require_character_access(
            db, character_id=adult_character_id, member_id=member_id
        )
    return product
