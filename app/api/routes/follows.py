from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_required_member_id
from app.api.content_locale import resolve_content_locale
from app.models.member.content_locale import ContentLocale
from app.api.schemas.character_list import CharacterCard, CharacterListResponse
from app.api.schemas.follow import FollowResponse
from app.db.session import get_db
from app.services.character import follow, list_following, unfollow
from app.api.content_access import require_character
from app.services.content_access import viewer_sees_adult

router = APIRouter(prefix="/api/v1", tags=["follows"])


@router.post("/characters/{character_id}/follow", response_model=FollowResponse)
async def follow_character(
    character_id: int,
    db: AsyncSession = Depends(get_db),
    member_id: int = Depends(get_required_member_id),
):
    await require_character(db, character_id=character_id, member_id=member_id)
    ok = await follow(db, member_id=member_id, character_id=character_id)
    if not ok:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="캐릭터를 찾을 수 없습니다.")
    await db.commit()
    return FollowResponse(character_id=character_id, following=True)


@router.delete("/characters/{character_id}/follow", response_model=FollowResponse)
async def unfollow_character(
    character_id: int,
    db: AsyncSession = Depends(get_db),
    member_id: int = Depends(get_required_member_id),
):
    ok = await unfollow(db, member_id=member_id, character_id=character_id)
    if not ok:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="캐릭터를 찾을 수 없습니다.")
    await db.commit()
    return FollowResponse(character_id=character_id, following=False)


@router.get("/members/me/following", response_model=CharacterListResponse)
async def my_following(
    locale: ContentLocale | None = None,
    db: AsyncSession = Depends(get_db),
    member_id: int = Depends(get_required_member_id),
):
    rows = await list_following(
        db, member_id, adult=await viewer_sees_adult(db, member_id)
    )
    # 사진을 같이 내려보낸다. 예전에는 이 목록만 사진이 비어 있어서, 팔로우한 캐릭터는
    # MY 탭에서 아바타가 빈 자리로 떨어졌다(대화 목록 쪽에는 있었다).
    content_locale = await resolve_content_locale(db, locale, member_id)
    cards = await CharacterCard.from_models(db, rows, member_id, locale=content_locale)
    return CharacterListResponse(characters=cards, next_cursor=None)
