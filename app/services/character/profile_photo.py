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
from app.services.storage import s3 as storage

ORIGINAL = "original"


async def profile_photo_urls(
    db: AsyncSession, character_ids: list[int]
) -> dict[int, str]:
    """character_id -> 프로필 사진 URL. 사진이 없는 캐릭터는 키가 없다."""
    if not character_ids:
        return {}
    rows = await db.execute(
        select(CharacterMedia.character_id, FileStore.key)
        .join(Media, Media.id == CharacterMedia.media_id)
        .join(
            FileStore,
            (FileStore.media_id == Media.id) & (FileStore.variant_type == ORIGINAL),
        )
        .where(
            CharacterMedia.character_id.in_(set(character_ids)),
            CharacterMedia.usage_type == ProfileUsage.PROFILE_PHOTO,
        )
        .order_by(CharacterMedia.character_id, CharacterMedia.content_order)
    )
    out: dict[int, str] = {}
    for character_id, key in rows.all():
        out.setdefault(character_id, storage.public_url(key))
    return out
