"""캐릭터 프로필 사진 URL 일괄 조회.

목록 화면(대화·쇼츠 등)이 아바타를 그리려면 캐릭터마다 사진 URL 이 필요하다. 행마다
따로 조회하면 N+1 이라, 화면이 들고 있는 id 를 한 번에 넘겨 받는다.

프로필 상세(character_get)와 같은 규칙을 쓴다 — 같은 캐릭터라면 어느 화면에서 보든
같은 사진이어야 한다(usage_type=profile_photo, content_order 앞선 것).
"""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.character.character_media import CharacterMedia, ProfileUsage
from app.models.media.file_store import FileStore
from app.models.media.media import Media
from app.services.media.thumbs import THUMB
from app.services.storage import s3 as storage

ORIGINAL = "original"
# 목록·아바타용 축소본(JPEG)은 `THUMB` 변형이다. 원본은 2MB 대라 40pt 아바타에 쓰기엔 과하다.
# 축소본은 배포 잡(character-media 끝의 scripts.build_profile_thumbs)이 만든다.


async def profile_photo_urls(
    db: AsyncSession, character_ids: list[int]
) -> dict[int, str]:
    """character_id -> 프로필 사진 URL. 사진이 없는 캐릭터는 키가 없다."""
    if not character_ids:
        return {}
    rows = await db.execute(
        select(CharacterMedia.character_id, FileStore.key)
        .join(Media, Media.id == CharacterMedia.media_id)
        # 썸네일이 있으면 그걸 쓴다. 없으면 원본으로 떨어진다.
        .join(
            FileStore,
            (FileStore.media_id == Media.id)
            & (FileStore.variant_type.in_([THUMB, ORIGINAL])),
        )
        .where(
            CharacterMedia.character_id.in_(set(character_ids)),
            CharacterMedia.usage_type == ProfileUsage.PROFILE_PHOTO,
        )
        # thumb 이 original 보다 앞에 오도록 정렬해 setdefault 가 썸네일을 먼저 집게 한다.
        .order_by(
            CharacterMedia.character_id,
            CharacterMedia.content_order,
            (FileStore.variant_type != THUMB),
        )
    )
    out: dict[int, str] = {}
    for character_id, key in rows.all():
        out.setdefault(character_id, storage.media_url(key))
    return out
