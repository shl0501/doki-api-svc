"""홈 탭 — 맨 위 배너.

배너 글자·그림·누르면 갈 곳·기간은 전부 `home_banner` 행이다. 앱은 받은 대로 그리고,
모르는 `link.type` 은 눌러도 무시한다. 그래서 새 배너 종류를 서버에 먼저 넣어도 옛 앱이 깨지지 않는다.
"""

from __future__ import annotations

from datetime import datetime, timezone

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.content_locale import resolve_content_locale
from app.api.deps import get_optional_member_id
from app.db.session import get_db
from app.models.home.home_banner import HomeBanner
from app.models.member.content_locale import ContentLocale

router = APIRouter(prefix="/api/v1", tags=["home"])


class BannerLink(BaseModel):
    type: str
    value: str | None = None


class HomeBannerItem(BaseModel):
    id: int
    badge: str | None = None
    title: str
    subtitle: str | None = None
    image_url: str | None = None
    link: BannerLink


class HomeBannerListResponse(BaseModel):
    banners: list[HomeBannerItem]


def _live(now: datetime):
    return (
        HomeBanner.is_active.is_(True),
        or_(HomeBanner.starts_at.is_(None), HomeBanner.starts_at <= now),
        or_(HomeBanner.ends_at.is_(None), HomeBanner.ends_at > now),
    )


@router.get("/home/banners", response_model=HomeBannerListResponse)
async def home_banners(
    locale: ContentLocale | None = None,
    db: AsyncSession = Depends(get_db),
    member_id: int | None = Depends(get_optional_member_id),
):
    content_locale = await resolve_content_locale(db, locale, member_id)
    rows = await db.scalars(
        select(HomeBanner)
        .where(*_live(datetime.now(timezone.utc)))
        .order_by(HomeBanner.sort_order, HomeBanner.id)
    )
    items = []
    for row in rows:
        text = row.text_for(content_locale)
        if text is None:
            continue
        items.append(
            HomeBannerItem(
                id=row.id,
                badge=text.get("badge") or None,
                title=text["title"],
                subtitle=text.get("subtitle") or None,
                image_url=row.image_url or None,
                link=BannerLink(type=row.link_type, value=row.link_value or None),
            )
        )
    return HomeBannerListResponse(banners=items)
