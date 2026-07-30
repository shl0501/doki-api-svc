from __future__ import annotations

from collections.abc import Sequence

from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.character.character_media import CharacterMedia
from app.models.media.file_store import FileStore
from app.models.media.media import Media
from app.models.media.media_tag import MediaTag


async def create_media_link(
    db: AsyncSession,
    *,
    character_id: int,
    usage_type: str,
    key: str,
    size: int,
    is_video: bool,
) -> CharacterMedia:
    """S3 파일을 media/file_store로 등록하고 character_media에 연결한다.

    content_order는 같은 character·usage_type의 다음 순번(append)으로 매긴다.
    """
    media = Media(media_type="video" if is_video else "image", status="ready")
    db.add(media)
    await db.flush()

    db.add(FileStore(media_id=media.id, variant_type="original", key=key, size_byte=size))

    current_max = await db.scalar(
        select(func.max(CharacterMedia.content_order)).where(
            CharacterMedia.character_id == character_id,
            CharacterMedia.usage_type == usage_type,
        )
    )
    order = 0 if current_max is None else current_max + 1

    cm = CharacterMedia(
        character_id=character_id,
        media_id=media.id,
        usage_type=usage_type,
        content_order=order,
    )
    db.add(cm)
    await db.flush()
    return cm


async def list_media_links(
    db: AsyncSession, character_id: int, usage_type: str | Sequence[str]
):
    """(CharacterMedia, key) 튜플을 content_order 순으로 반환.

    usage_type은 단일 값 또는 값 목록(예: 프로필의 explore_video·profile_photo 전체)을 받는다.
    """
    usage_types = [usage_type] if isinstance(usage_type, str) else list(usage_type)
    rows = await db.execute(
        select(CharacterMedia, FileStore.key)
        .join(Media, Media.id == CharacterMedia.media_id)
        .join(
            FileStore,
            (FileStore.media_id == Media.id) & (FileStore.variant_type == "original"),
        )
        .where(
            CharacterMedia.character_id == character_id,
            CharacterMedia.usage_type.in_(usage_types),
        )
        .order_by(CharacterMedia.content_order, CharacterMedia.id)
    )
    return rows.all()


async def delete_media_link_by_key_prefix(db: AsyncSession, key_prefix: str) -> int:
    """key prefix로 character_media·file_store·media 행을 삭제."""
    fs = await db.scalar(select(FileStore).where(FileStore.key.like(f"{key_prefix}%")))
    if fs is None:
        return 0
    media_id = fs.media_id
    await db.execute(delete(MediaTag).where(MediaTag.media_id == media_id))
    await db.execute(delete(CharacterMedia).where(CharacterMedia.media_id == media_id))
    await db.execute(delete(FileStore).where(FileStore.media_id == media_id))
    await db.execute(delete(Media).where(Media.id == media_id))
    return 1
