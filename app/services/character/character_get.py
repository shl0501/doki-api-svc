from dataclasses import dataclass, field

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
    # 관계 단계 → 그 단계의 미리보기 영상 URL(ADR-0016). 단계가 오르면 의상·장소가 통째로
    # 바뀌므로 "이번 단계의 그 사람"을 보여 주는 자리다. 아직 안 만든 단계는 키가 없다.
    stage_preview_urls: dict[str, str] = field(default_factory=dict)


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
    stage_preview_urls: dict[str, str] = {}
    for cm, key in await list_media_links(
        db,
        character_id,
        [ProfileUsage.PROFILE_PHOTO, ProfileUsage.EXPLORE_VIDEO, ProfileUsage.STAGE_PREVIEW],
    ):
        if cm.usage_type == ProfileUsage.PROFILE_PHOTO:
            if profile_photo_url is None:
                profile_photo_url = storage.public_url(key)
        elif cm.usage_type == ProfileUsage.EXPLORE_VIDEO:
            if profile_video_url is None:
                profile_video_url = storage.public_url(key)
        elif cm.usage_type == ProfileUsage.STAGE_PREVIEW and cm.stage is not None:
            # 한 단계에 한 편이다. 같은 단계가 여러 행이면 content_order 가 앞선 것을 쓴다
            # — 프로필 사진·영상과 같은 규칙이라 화면들이 같은 파일을 가리킨다.
            stage_preview_urls.setdefault(str(cm.stage), storage.public_url(key))

    return CharacterProfileResult(
        character=character,
        gallery_count=gallery_count or 0,
        is_following=is_following,
        profile_photo_url=profile_photo_url,
        profile_video_url=profile_video_url,
        stage_preview_urls=stage_preview_urls,
    )
