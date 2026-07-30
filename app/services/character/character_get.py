from dataclasses import dataclass

from sqlalchemy import exists, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.character.character import Character
from app.models.character.character_follow import CharacterFollow
from app.models.character.character_media import ProfileUsage
from app.models.gallery.gallery import Gallery
from app.services import storage
from app.services.character.media import list_media_links


@dataclass
class CharacterProfileResult:
    character: Character
    gallery_count: int
    is_following: bool | None
    profile_photo_url: str | None = None
    profile_video_url: str | None = None


async def get_character_profile(
    db: AsyncSession,
    character_id: int,
    member_id: int | None = None,
) -> CharacterProfileResult | None:
    character = await db.get(Character, character_id)
    if not character:
        return None

    gallery_count = await db.scalar(
        select(func.count(Gallery.id)).where(Gallery.character_id == character_id)
    )

    is_following = None
    if member_id is not None:
        is_following = await db.scalar(
            select(
                exists().where(
                    CharacterFollow.character_id == character_id,
                    CharacterFollow.member_id == member_id,
                )
            )
        )

    # 프로필 슬롯(ADR-0010) 미디어. 같은 usage_type이 여러 개면 content_order 첫 행을 쓴다
    # — 탐색 피드(list_explore)와 같은 규칙이라 두 화면이 같은 파일을 가리킨다.
    profile_photo_url = None
    profile_video_url = None
    for cm, key in await list_media_links(
        db, character_id, [ProfileUsage.PROFILE_PHOTO, ProfileUsage.EXPLORE_VIDEO]
    ):
        if cm.usage_type == ProfileUsage.PROFILE_PHOTO:
            if profile_photo_url is None:
                profile_photo_url = storage.public_url(key)
        elif cm.usage_type == ProfileUsage.EXPLORE_VIDEO:
            if profile_video_url is None:
                profile_video_url = storage.public_url(key)

    return CharacterProfileResult(
        character=character,
        gallery_count=gallery_count or 0,
        is_following=is_following,
        profile_photo_url=profile_photo_url,
        profile_video_url=profile_video_url,
    )
