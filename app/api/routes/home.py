"""홈 탭 — 맨 위 배너.

배너 글자·그림·누르면 갈 곳·기간은 전부 `home_banner` 행이다. 앱은 받은 대로 그리고,
모르는 `link.type` 은 눌러도 무시한다. 그래서 새 배너 종류를 서버에 먼저 넣어도 옛 앱이 깨지지 않는다.
"""

from __future__ import annotations

from datetime import datetime, timezone

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.content_locale import resolve_content_locale
from app.api.deps import get_optional_member_id
from app.config import Settings, get_settings
from app.db.session import get_db
from app.models.character.character import Character
from app.models.home.home_banner import HomeBanner
from app.models.member.content_locale import ContentLocale
from app.services import app_settings
from app.services.payment.region import viewer_country
from app.services.character.character_list import listed_filter
from app.services.character.profile_fields import localized_profile_fields
from app.services.character.profile_photo import profile_photo_urls
from app.services.character.ranking import daily_pick
from app.services.character.availability import client_lists_all_characters
from app.services.content_access import audience_filter, viewer_lists_adult_items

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
    request: Request,
    locale: ContentLocale | None = None,
    db: AsyncSession = Depends(get_db),
    member_id: int | None = Depends(get_optional_member_id),
    settings: Settings = Depends(get_settings),
):
    content_locale = await resolve_content_locale(db, locale, member_id)
    # 나라별 배너(`countries`). 접속 국가는 결제와 같은 CloudFront 헤더로 본다(모르면 KR).
    country = viewer_country(request, settings)
    rows = await db.scalars(
        select(HomeBanner)
        .where(*_live(datetime.now(timezone.utc)))
        .order_by(HomeBanner.sort_order, HomeBanner.id)
    )
    items = []
    for row in rows:
        if not row.shown_in(country):
            continue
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
    daily = await _daily_meet(db, content_locale, member_id)
    if daily is not None:
        # 운영 배너 첫 장 다음 자리. 운영 배너가 없으면 맨 앞이다.
        items.insert(min(1, len(items)), daily)
    return HomeBannerListResponse(banners=items)


#: '오늘의 만남' 딱지 글자. 배너 행이 아니라 서버가 만드는 한 장이라 언어별 글자를 여기 둔다.
DAILY_MEET_BADGE = {"ko": "오늘의 만남", "en": "Today's pick", "ja": "今日の出会い", "hi": "आज की मुलाक़ात", "es": "El encuentro de hoy", "yue": "今日相遇"}
#: 배너 행 id 와 겹치지 않게 음수를 쓴다. 앱은 id 를 목록 열쇠로만 쓴다.
DAILY_MEET_BANNER_ID = -1


async def _daily_meet(
    db: AsyncSession, locale: str, member_id: int | None
) -> HomeBannerItem | None:
    """`home.daily_meet_enabled` 가 켜져 있으면 오늘의 한 명을 배너 한 장으로. 꺼져 있거나 고를 사람이 없으면 None.

    후보는 지금 이 사람의 목록에 오르는 캐릭터(숨김·성인 노출 규칙 그대로) 중 `home.daily_meet_ids`
    (비우면 전부)다. 제목은 이름, 부제는 소개 한 줄(요청 언어), 누르면 프로필.
    """
    try:
        if not await app_settings.get(db, app_settings.HOME_DAILY_MEET_ENABLED):
            return None
        pool = await app_settings.get(db, app_settings.HOME_DAILY_MEET_IDS)
    except app_settings.AppSettingError:
        return None
    stmt = select(Character.id).where(
        await listed_filter(
            db, web=await client_lists_all_characters(db), member_id=member_id
        ),
        audience_filter(adult=await viewer_lists_adult_items(db)),
    )
    if pool:
        stmt = stmt.where(Character.id.in_(pool))
    picked = daily_pick(list(await db.scalars(stmt)))
    if picked is None:
        return None
    character = await db.get(Character, picked)
    fields = (await localized_profile_fields(db, [picked], locale)).get(picked, {})
    photo = (await profile_photo_urls(db, [picked])).get(picked)
    return HomeBannerItem(
        id=DAILY_MEET_BANNER_ID,
        badge=DAILY_MEET_BADGE.get(locale, DAILY_MEET_BADGE["en"]),
        title=fields.get("name") or character.name or "",
        subtitle=fields.get("tagline") or character.tagline or None,
        image_url=photo,
        link=BannerLink(type="character", value=str(picked)),
    )
