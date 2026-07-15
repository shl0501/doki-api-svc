from __future__ import annotations

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models.character.character import Character
from app.models.media.file_store import FileStore
from app.models.media.media import Media
from app.models.video.character_video import CharacterVideo
from app.models.video.character_video_trigger import CharacterVideoTrigger


async def character_exists(db: AsyncSession, character_id: int) -> bool:
    return (
        await db.scalar(select(Character.id).where(Character.id == character_id))
    ) is not None


async def create_video(
    db: AsyncSession,
    *,
    character_id: int,
    context: str,
    key: str,
    size: int,
    is_video: bool,
    description: str | None,
    triggers: list[str],
    emotion: str | None,
    intent: str | None,
) -> CharacterVideo:
    """S3에 올라간 파일을 media/file_store로 등록하고 character_video 카탈로그 행을 만든다.

    triggers는 각각 character_video_trigger 행으로 저장한다.
    """
    media = Media(media_type="video" if is_video else "image", status="ready")
    db.add(media)
    await db.flush()

    db.add(
        FileStore(
            media_id=media.id,
            variant_type="original",
            key=key,
            size_byte=size,
        )
    )
    cv = CharacterVideo(
        character_id=character_id,
        media_id=media.id,
        context=context,
        description=description,
        emotion=emotion,
        intent=intent,
    )
    db.add(cv)
    await db.flush()

    for value in triggers:
        db.add(CharacterVideoTrigger(character_video_id=cv.id, value=value))
    await db.flush()
    return cv


async def list_videos(db: AsyncSession, character_id: int, context: str):
    """(CharacterVideo, key) 튜플 목록을 최신순으로 반환(triggers eager-load)."""
    rows = await db.execute(
        select(CharacterVideo, FileStore.key)
        .join(Media, Media.id == CharacterVideo.media_id)
        .join(
            FileStore,
            (FileStore.media_id == Media.id) & (FileStore.variant_type == "original"),
        )
        .options(selectinload(CharacterVideo.triggers))
        .where(
            CharacterVideo.character_id == character_id,
            CharacterVideo.context == context,
        )
        .order_by(CharacterVideo.created_at.desc())
    )
    return rows.all()


async def update_video_by_key_prefix(
    db: AsyncSession,
    key_prefix: str,
    *,
    description: str | None,
    triggers: list[str],
    emotion: str | None,
) -> str | None:
    """key prefix로 character_video를 찾아 설명·감정·트리거를 대체. 성공 시 key 반환, 없으면 None."""
    fs = await db.scalar(select(FileStore).where(FileStore.key.like(f"{key_prefix}%")))
    if fs is None:
        return None
    cv = await db.scalar(
        select(CharacterVideo).where(CharacterVideo.media_id == fs.media_id)
    )
    if cv is None:
        return None
    cv.description = description
    cv.emotion = emotion
    await db.execute(
        delete(CharacterVideoTrigger).where(CharacterVideoTrigger.character_video_id == cv.id)
    )
    for value in triggers:
        db.add(CharacterVideoTrigger(character_video_id=cv.id, value=value))
    await db.flush()
    return fs.key


async def delete_video_by_key_prefix(db: AsyncSession, key_prefix: str) -> int:
    """key가 해당 asset 폴더로 시작하는 미디어의 character_video(+trigger)·file_store·media 삭제."""
    fs = await db.scalar(select(FileStore).where(FileStore.key.like(f"{key_prefix}%")))
    if fs is None:
        return 0
    media_id = fs.media_id
    cv_ids = (
        await db.execute(select(CharacterVideo.id).where(CharacterVideo.media_id == media_id))
    ).scalars().all()
    if cv_ids:
        await db.execute(
            delete(CharacterVideoTrigger).where(
                CharacterVideoTrigger.character_video_id.in_(cv_ids)
            )
        )
    await db.execute(delete(CharacterVideo).where(CharacterVideo.media_id == media_id))
    await db.execute(delete(FileStore).where(FileStore.media_id == media_id))
    await db.execute(delete(Media).where(Media.id == media_id))
    return 1
