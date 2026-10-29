"""운영 API — 유료 콘텐츠와 앱 설정을 **앱·웹을 고치지 않고** 바꾼다.

앱은 숏츠·게시글·특별행동의 유료 여부·가격·등급·노출을 서버 응답(`is_paid`·`locked`·
`product_id`·`price_version`·`unlock_cost`·`credit_price`·`action_category`)으로만 그린다.
그래서 여기서 값을 바꾸면 다음 목록 요청부터 세 앱에 그대로 반영된다.

- 숏츠와 같은 미디어의 게시글은 **같은 콘텐츠**다(2026-10-04 운영 규칙). 노출·등급·캡션은 둘을
  함께 바꾼다. 유료 여부와 가격은 숏츠 쪽 상품이 정본이다(게시글은 짝 숏츠를 보고 잠긴다).
- 지우지 않고 **내린다**(`is_active=false`). 산 사람의 권한·좋아요가 남고, 실수면 되돌린다.
- 가격을 바꾸면 `price_version` 이 오른다. 옛 가격을 보고 누른 구매는 409 로 막혀 모르는 값에
  결제되지 않는다.

새 콘텐츠 올리기(파일 업로드)는 지금처럼 `scripts/load_content_media.py` 배포 잡이다.
인증은 `X-Admin-Token`(admin_payments 와 같다).
"""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.routes.admin_payments import require_admin_token
from app.db.session import get_db
from app.models.character.character import Character
from app.models.character.character_action import CharacterAction
from app.models.character.character_category import CharacterCategory, CharacterCategoryMember
from app.models.credit.product import Product, ProductShorts
from app.models.gallery.gallery import Gallery
from app.models.home.home_banner import HomeBanner
from app.models.gallery.gallery_media import GalleryMedia
from app.models.media.access_tier import ContentAccessTier
from app.models.shorts.shorts import Shorts
from app.models.system.app_config import AppConfig
from app.services import app_settings
from app.services.character.action_category import storage_action_category

router = APIRouter(
    prefix="/api/v1/admin/content",
    tags=["admin"],
    dependencies=[Depends(require_admin_token)],
)

Rating = Literal["ALL", "ADULT"]


# ------------------------------------------------------------------ 숏츠·게시글


class ShortsAdminItem(BaseModel):
    id: int
    character_id: int
    media_id: int
    caption: str | None
    audience_rating: str
    is_paid: bool
    credit_price: int | None
    product_id: int | None
    price_version: int | None
    is_active: bool
    sort_order: int
    gallery_ids: list[int]


class ShortsAdminUpdate(BaseModel):
    """보낸 칸만 바꾼다."""

    is_paid: bool | None = None
    #: 유료일 때의 크레딧 가격. 유료로 돌리면서 기존 가격이 없으면 꼭 보내야 한다.
    credit_price: int | None = Field(default=None, gt=0)
    audience_rating: Rating | None = None
    is_active: bool | None = None
    caption: str | None = None
    sort_order: int | None = None


async def _twin_galleries(db: AsyncSession, shorts: Shorts) -> list[Gallery]:
    """같은 미디어를 쓰는 같은 캐릭터의 게시글."""
    return list(
        await db.scalars(
            select(Gallery)
            .join(GalleryMedia, GalleryMedia.gallery_id == Gallery.id)
            .where(
                GalleryMedia.media_id == shorts.media_id,
                Gallery.character_id == shorts.character_id,
            )
        )
    )


async def _primary_offer(db: AsyncSession, shorts_id: int) -> Product | None:
    return await db.scalar(
        select(Product)
        .join(ProductShorts, ProductShorts.product_id == Product.id)
        .where(ProductShorts.shorts_id == shorts_id, ProductShorts.is_primary_offer.is_(True))
        .order_by(Product.id.desc())
    )


async def _item(db: AsyncSession, shorts: Shorts) -> ShortsAdminItem:
    offer = await _primary_offer(db, shorts.id)
    paid = shorts.access_tier == ContentAccessTier.PAID
    return ShortsAdminItem(
        id=shorts.id,
        character_id=shorts.character_id,
        media_id=shorts.media_id,
        caption=shorts.caption,
        audience_rating=shorts.audience_rating,
        is_paid=paid,
        credit_price=(offer.credit_price if offer is not None else shorts.unlock_cost) if paid else None,
        product_id=offer.id if offer is not None and paid else None,
        price_version=offer.price_version if offer is not None and paid else None,
        is_active=shorts.is_active,
        sort_order=shorts.sort_order,
        gallery_ids=[g.id for g in await _twin_galleries(db, shorts)],
    )


@router.get("/shorts", response_model=list[ShortsAdminItem])
async def list_shorts(
    character_id: int | None = None,
    include_inactive: bool = True,
    db: AsyncSession = Depends(get_db),
):
    stmt = select(Shorts).order_by(Shorts.character_id, Shorts.sort_order.desc(), Shorts.id.desc())
    if character_id is not None:
        stmt = stmt.where(Shorts.character_id == character_id)
    if not include_inactive:
        stmt = stmt.where(Shorts.is_active.is_(True))
    return [await _item(db, s) for s in await db.scalars(stmt)]


async def _load_shorts(db: AsyncSession, shorts_id: int) -> Shorts:
    shorts = await db.get(Shorts, shorts_id)
    if shorts is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="숏츠를 찾을 수 없습니다.")
    return shorts


async def _apply_price(db: AsyncSession, shorts: Shorts, *, paid: bool, price: int | None) -> None:
    offer = await _primary_offer(db, shorts.id)
    if not paid:
        shorts.access_tier = ContentAccessTier.FREE
        shorts.unlock_cost = None
        if offer is not None:
            # 상품은 남긴다(산 기록이 가리킨다). 팔지 않을 뿐이다.
            offer.is_active = False
        return

    price = price or (offer.credit_price if offer is not None else None) or shorts.unlock_cost
    if not price:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={"code": "PRICE_REQUIRED", "message": "유료로 돌리려면 credit_price 가 필요합니다."},
        )
    shorts.access_tier = ContentAccessTier.PAID
    shorts.unlock_cost = price
    if offer is None:
        offer = Product(
            code=f"shorts-admin-{shorts.id}",
            product_type="shorts",
            name=f"쇼츠 #{shorts.id} (캐릭터 {shorts.character_id})",
            credit_price=price,
            price_version=1,
            is_active=shorts.is_active,
        )
        db.add(offer)
        await db.flush()
        db.add(ProductShorts(product_id=offer.id, shorts_id=shorts.id, is_primary_offer=True))
        return
    if offer.credit_price != price:
        offer.credit_price = price
        # 옛 가격을 보고 누른 구매는 409 로 막힌다 — 모르는 값에 결제되지 않는다.
        offer.price_version += 1
    offer.is_active = shorts.is_active


@router.patch("/shorts/{shorts_id}", response_model=ShortsAdminItem)
async def update_shorts(
    shorts_id: int, body: ShortsAdminUpdate, db: AsyncSession = Depends(get_db)
):
    shorts = await _load_shorts(db, shorts_id)
    twins = await _twin_galleries(db, shorts)

    if body.is_active is not None:
        shorts.is_active = body.is_active
        for g in twins:
            g.is_active = body.is_active
    if body.audience_rating is not None:
        shorts.audience_rating = body.audience_rating
        for g in twins:
            g.audience_rating = body.audience_rating
    if body.caption is not None:
        shorts.caption = body.caption or None
        for g in twins:
            g.caption = body.caption or None
    if body.sort_order is not None:
        shorts.sort_order = body.sort_order

    paid_now = shorts.access_tier == ContentAccessTier.PAID
    want_paid = body.is_paid if body.is_paid is not None else paid_now
    if body.is_paid is not None or body.credit_price is not None or body.is_active is not None:
        if want_paid or paid_now:
            await _apply_price(db, shorts, paid=want_paid, price=body.credit_price)

    await db.commit()
    return await _item(db, shorts)


@router.delete("/shorts/{shorts_id}", response_model=ShortsAdminItem)
async def hide_shorts(shorts_id: int, db: AsyncSession = Depends(get_db)):
    """내린다 — 숏츠와 같은 미디어의 게시글을 함께, 상품 판매도 멈춘다. 행은 남는다."""
    return await update_shorts(shorts_id, ShortsAdminUpdate(is_active=False), db)


# ------------------------------------------------------------------ 특별행동


class ActionAdminItem(BaseModel):
    id: int
    character_id: int
    label: str
    action_category: str | None
    is_paid: bool
    #: 이 행동의 가격. 비어 있으면 전역 `price.call_action_cost`.
    credit_price: int | None
    audience_rating: str
    is_active: bool
    sort_order: int | None


class ActionAdminUpdate(BaseModel):
    is_paid: bool | None = None
    credit_price: int | None = Field(default=None, gt=0)
    #: true 면 행동별 가격을 지워 전역 가격으로 돌린다.
    clear_credit_price: bool = False
    action_category: str | None = Field(default=None, min_length=1, max_length=20)
    audience_rating: Rating | None = None
    is_active: bool | None = None
    sort_order: int | None = None
    label: str | None = Field(default=None, min_length=1)


def _action_item(action: CharacterAction) -> ActionAdminItem:
    return ActionAdminItem(
        id=action.id,
        character_id=action.character_id,
        label=action.label,
        action_category=action.action_category,
        is_paid=action.access_tier == "paid",
        credit_price=action.credit_price,
        audience_rating=action.audience_rating,
        is_active=action.is_active,
        sort_order=action.sort_order,
    )


@router.get("/actions", response_model=list[ActionAdminItem])
async def list_actions(character_id: int | None = None, db: AsyncSession = Depends(get_db)):
    stmt = select(CharacterAction).order_by(CharacterAction.character_id, CharacterAction.sort_order)
    if character_id is not None:
        stmt = stmt.where(CharacterAction.character_id == character_id)
    return [_action_item(a) for a in await db.scalars(stmt)]


@router.patch("/actions/{action_id}", response_model=ActionAdminItem)
async def update_action(
    action_id: int, body: ActionAdminUpdate, db: AsyncSession = Depends(get_db)
):
    action = await db.get(CharacterAction, action_id)
    if action is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="특별행동을 찾을 수 없습니다.")
    if body.is_paid is not None:
        action.access_tier = "paid" if body.is_paid else "free"
    if body.clear_credit_price:
        action.credit_price = None
    elif body.credit_price is not None:
        action.credit_price = body.credit_price
    if body.action_category is not None:
        action.action_category = storage_action_category(body.action_category)
    if body.audience_rating is not None:
        action.audience_rating = body.audience_rating
    if body.is_active is not None:
        action.is_active = body.is_active
    if body.sort_order is not None:
        action.sort_order = body.sort_order
    if body.label is not None:
        action.label = body.label
    await db.commit()
    return _action_item(action)


# ------------------------------------------------------------------ 앱 설정


class ConfigItem(BaseModel):
    key: str
    value: str
    is_public: bool
    description: str | None


class ConfigUpdate(BaseModel):
    value: str
    #: 새 키를 만들 때만 쓴다. 기존 키의 공개 여부는 바꾸지 않는다(실수로 비공개 값이 새지 않게).
    is_public: bool | None = None
    description: str | None = None


@router.get("/config", response_model=list[ConfigItem])
async def list_config(db: AsyncSession = Depends(get_db)):
    rows = await db.scalars(select(AppConfig).order_by(AppConfig.key))
    return [
        ConfigItem(key=r.key, value=r.value, is_public=r.is_public, description=r.description)
        for r in rows
    ]


@router.put("/config/{key}", response_model=ConfigItem)
async def put_config(key: str, body: ConfigUpdate, db: AsyncSession = Depends(get_db)):
    """값을 바꾼다. 서버가 타입을 아는 키(app_settings)는 검사하고, 틀리면 저장하지 않는다."""
    known = {s.key: s for s in app_settings.ALL_SETTINGS}.get(key)
    if known is not None:
        try:
            known.parse(body.value)
        except ValueError as exc:
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail={"code": "INVALID_VALUE", "message": f"{key}: {exc}"},
            ) from exc
    row = await db.get(AppConfig, key)
    if row is None:
        row = AppConfig(
            key=key,
            value=body.value,
            is_public=bool(body.is_public) if known is None else known.is_public,
            description=body.description,
        )
        db.add(row)
    else:
        row.value = body.value
        if body.description is not None:
            row.description = body.description
    await db.commit()
    app_settings.invalidate()
    return ConfigItem(key=row.key, value=row.value, is_public=row.is_public, description=row.description)


# ------------------------------------------------------------------ 홈 캐릭터 칩


class CategoryAdminItem(BaseModel):
    key: str
    labels: dict[str, str]
    sort_order: int
    is_active: bool
    character_ids: list[int]


class CategoryAdminUpsert(BaseModel):
    """없으면 만들고 있으면 보낸 칸만 바꾼다. 만들 때는 `labels` 가 꼭 있어야 한다."""

    labels: dict[str, str] | None = None
    sort_order: int | None = None
    is_active: bool | None = None


class CategoryMembersUpdate(BaseModel):
    #: 이 칩에 나올 캐릭터 전부. 보낸 목록으로 **바꿔 넣는다**(빠진 캐릭터는 칩에서 빠진다).
    character_ids: list[int]


async def _category_item(db: AsyncSession, c: CharacterCategory) -> CategoryAdminItem:
    ids = await db.scalars(
        select(CharacterCategoryMember.character_id)
        .where(CharacterCategoryMember.category_id == c.id)
        .order_by(CharacterCategoryMember.character_id)
    )
    return CategoryAdminItem(
        key=c.key, labels=c.labels or {}, sort_order=c.sort_order,
        is_active=c.is_active, character_ids=list(ids),
    )


async def _category_or_404(db: AsyncSession, key: str) -> CharacterCategory:
    row = await db.scalar(select(CharacterCategory).where(CharacterCategory.key == key))
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail={"code": "CATEGORY_NOT_FOUND"})
    return row


@router.get("/categories", response_model=list[CategoryAdminItem])
async def list_categories(db: AsyncSession = Depends(get_db)):
    """꺼진 칩까지 전부. 앱에 나가는 목록은 `GET /api/v1/characters/categories`."""
    rows = await db.scalars(
        select(CharacterCategory).order_by(CharacterCategory.sort_order, CharacterCategory.id)
    )
    return [await _category_item(db, c) for c in rows]


@router.put("/categories/{key}", response_model=CategoryAdminItem)
async def put_category(key: str, body: CategoryAdminUpsert, db: AsyncSession = Depends(get_db)):
    """칩을 더하거나 이름·순서·노출을 바꾼다. 지우지 않는다 — 내릴 때는 `is_active=false`."""
    row = await db.scalar(select(CharacterCategory).where(CharacterCategory.key == key))
    if row is None:
        if not body.labels:
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail={"code": "LABELS_REQUIRED", "message": "새 칩은 labels 가 필요하다"},
            )
        row = CharacterCategory(
            key=key, labels=body.labels,
            sort_order=body.sort_order if body.sort_order is not None else 0,
            is_active=body.is_active if body.is_active is not None else True,
        )
        db.add(row)
    else:
        if body.labels is not None:
            row.labels = body.labels
        if body.sort_order is not None:
            row.sort_order = body.sort_order
        if body.is_active is not None:
            row.is_active = body.is_active
    await db.commit()
    return await _category_item(db, row)


@router.put("/categories/{key}/characters", response_model=CategoryAdminItem)
async def put_category_characters(
    key: str, body: CategoryMembersUpdate, db: AsyncSession = Depends(get_db)
):
    row = await _category_or_404(db, key)
    wanted = sorted(set(body.character_ids))
    known = set(await db.scalars(select(Character.id).where(Character.id.in_(wanted)))) if wanted else set()
    missing = [i for i in wanted if i not in known]
    if missing:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={"code": "CHARACTER_NOT_FOUND", "character_ids": missing},
        )
    await db.execute(delete(CharacterCategoryMember).where(CharacterCategoryMember.category_id == row.id))
    for cid in wanted:
        db.add(CharacterCategoryMember(category_id=row.id, character_id=cid))
    await db.commit()
    return await _category_item(db, row)


# ------------------------------------------------------------------ 홈 배너


class BannerAdminItem(BaseModel):
    id: int
    texts: dict[str, dict[str, str]]
    image_url: str | None
    link_type: str
    link_value: str | None
    sort_order: int
    is_active: bool
    starts_at: datetime | None
    ends_at: datetime | None


class BannerAdminWrite(BaseModel):
    """만들 때는 `texts` 에 ko title 이 꼭 있어야 한다. 고칠 때는 보낸 칸만 바꾼다."""

    #: `{"ko": {"badge": "새 캐릭터", "title": "남규리가 왔어요", "subtitle": "24세 · 아이돌"}}`
    texts: dict[str, dict[str, str]] | None = None
    image_url: str | None = None
    link_type: str | None = Field(default=None, max_length=30)
    link_value: str | None = None
    sort_order: int | None = None
    is_active: bool | None = None
    starts_at: datetime | None = None
    ends_at: datetime | None = None


def _banner_item(b: HomeBanner) -> BannerAdminItem:
    return BannerAdminItem(
        id=b.id, texts=b.texts or {}, image_url=b.image_url, link_type=b.link_type,
        link_value=b.link_value, sort_order=b.sort_order, is_active=b.is_active,
        starts_at=b.starts_at, ends_at=b.ends_at,
    )


def _check_banner(b: HomeBanner) -> None:
    if not ((b.texts or {}).get("ko") or {}).get("title"):
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={"code": "KO_TITLE_REQUIRED", "message": "texts.ko.title 이 필요하다"},
        )
    if b.starts_at and b.ends_at and b.ends_at <= b.starts_at:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={"code": "INVALID_PERIOD", "message": "ends_at 이 starts_at 보다 뒤여야 한다"},
        )


def _apply_banner(b: HomeBanner, body: BannerAdminWrite) -> None:
    for field in body.model_fields_set:
        setattr(b, field, getattr(body, field))


@router.get("/banners", response_model=list[BannerAdminItem])
async def list_banners(db: AsyncSession = Depends(get_db)):
    """꺼진 것·기간 지난 것까지 전부. 앱에 나가는 목록은 `GET /api/v1/home/banners`."""
    rows = await db.scalars(select(HomeBanner).order_by(HomeBanner.sort_order, HomeBanner.id))
    return [_banner_item(b) for b in rows]


@router.post("/banners", response_model=BannerAdminItem, status_code=status.HTTP_201_CREATED)
async def create_banner(body: BannerAdminWrite, db: AsyncSession = Depends(get_db)):
    row = HomeBanner(texts={}, link_type="none", sort_order=0, is_active=True)
    _apply_banner(row, body)
    if row.link_type is None:
        row.link_type = "none"
    _check_banner(row)
    db.add(row)
    await db.commit()
    return _banner_item(row)


@router.patch("/banners/{banner_id}", response_model=BannerAdminItem)
async def update_banner(banner_id: int, body: BannerAdminWrite, db: AsyncSession = Depends(get_db)):
    """고친다. 지우지 않는다 — 내릴 때는 `is_active=false`."""
    row = await db.get(HomeBanner, banner_id)
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail={"code": "BANNER_NOT_FOUND"})
    _apply_banner(row, body)
    if row.link_type is None:
        row.link_type = "none"
    _check_banner(row)
    await db.commit()
    return _banner_item(row)
