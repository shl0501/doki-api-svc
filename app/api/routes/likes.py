"""내가 좋아요한 것 목록 — MY 탭이 쓴다.

좋아요는 이미 쇼츠·갤러리에 각각 붙어 있지만(POST .../like) "내가 누른 것"을 되짚는
경로가 없었다. 화면은 목업으로 채워져 있었다.

썸네일 URL 을 함께 준다. media_id 만 주면 클라이언트가 그릴 수 없고, 목록은 작은
그림이 여러 개 깔리는 자리라 원본(2~3MB)이 아니라 축소본을 가리켜야 한다.
"""

from typing import Annotated

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_required_member_id
from app.api.content_locale import resolve_content_locale
from app.models.member.content_locale import ContentLocale
from app.api.schemas.likes import LikedGalleryListResponse, LikedShortsListResponse
from app.db.session import get_db
from app.services import likes
from app.services.content_access import viewer_sees_adult

router = APIRouter(prefix="/api/v1/members/me/likes", tags=["likes"])


@router.get("/shorts", response_model=LikedShortsListResponse)
async def liked_shorts(
    locale: ContentLocale | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 30,
    db: AsyncSession = Depends(get_db),
    member_id: int = Depends(get_required_member_id),
):
    items = await likes.liked_shorts(
        db,
        member_id=member_id,
        limit=limit,
        adult=await viewer_sees_adult(db, member_id),
        locale=await resolve_content_locale(db, locale, member_id),
    )
    return LikedShortsListResponse(items=items)


@router.get("/gallery", response_model=LikedGalleryListResponse)
async def liked_gallery(
    limit: Annotated[int, Query(ge=1, le=200)] = 60,
    db: AsyncSession = Depends(get_db),
    member_id: int = Depends(get_required_member_id),
):
    """좋아요한 게시글에 담긴 미디어를 한 장씩 편다.

    게시글 단위로 주면 화면이 캡션·묶음을 다시 풀어야 한다. MY 탭은 사진·영상만
    훑는 자리라 여기서 펴서 내려보낸다.
    """
    items = await likes.liked_gallery_media(
        db,
        member_id=member_id,
        limit=limit,
        adult=await viewer_sees_adult(db, member_id),
    )
    return LikedGalleryListResponse(items=items)
