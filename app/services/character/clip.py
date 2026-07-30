from __future__ import annotations

from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models.character.character_clip import (
    CharacterClip,
    ClipMood,
    ClipPlayType,
    ClipStatus,
)
from app.models.character.character_clip_slot import CharacterClipSlot
from app.models.character.character_clip_trigger import CharacterClipTrigger
from app.models.media.file_store import FileStore
from app.models.media.media import Media
from app.services import storage

ORIGINAL = "original"
# 발화 클립의 역재생본. 정재생 T초 뒤 이 파일의 (길이-T) 지점부터 이어 재생하면
# 실시간 역디코딩 없이 매끄럽게 되감긴다.
REVERSE = "reverse"


async def register_clip(
    db: AsyncSession,
    *,
    character_id: int,
    clip_key: str,
    key: str,
    size: int,
    is_video: bool,
    generation: str = "v1",
    title: str | None = None,
    description: str | None = None,
    mood: str | None = None,
    status: str = ClipStatus.DRAFT,
    source: str | None = None,
    meta: dict[str, Any] | None = None,
    width: int | None = None,
    height: int | None = None,
    duration: int | None = None,
    slots: list[dict[str, Any]] | None = None,
    triggers: list[str] | None = None,
) -> CharacterClip:
    """S3에 올라간 영상을 자산(character_clip)으로 등록한다. 같은 클립이면 갱신한다.

    (character_id, clip_key, generation)이 같으면 새 행을 만들지 않고 기존 자산의 메타·파일
    정보를 갱신하고 슬롯·트리거를 통째로 교체한다. 파이프라인이 같은 카탈로그를 다시 돌려도
    행과 파일이 늘어나지 않는다.
    """
    slots = slots or []
    triggers = triggers or []

    clip = await db.scalar(
        select(CharacterClip).where(
            CharacterClip.character_id == character_id,
            CharacterClip.clip_key == clip_key,
            CharacterClip.generation == generation,
        )
    )

    if clip is None:
        media = Media(media_type="video" if is_video else "image", status="ready")
        db.add(media)
        await db.flush()
        clip = CharacterClip(character_id=character_id, media_id=media.id, clip_key=clip_key)
        db.add(clip)
        media_id = media.id
    else:
        media_id = clip.media_id

    clip.generation = generation
    clip.title = title
    clip.description = description
    clip.mood = mood
    clip.status = status
    clip.source = source
    clip.meta = meta

    # 파일 정보(file_store)도 원본 variant 한 행으로 유지한다. 재등록이면 덮어쓴다.
    fs = await db.scalar(
        select(FileStore).where(
            FileStore.media_id == media_id, FileStore.variant_type == ORIGINAL
        )
    )
    if fs is None:
        fs = FileStore(media_id=media_id, variant_type=ORIGINAL, key=key, size_byte=size)
        db.add(fs)
    fs.key = key
    fs.size_byte = size
    fs.width = width
    fs.height = height
    fs.length = duration

    await db.flush()

    await db.execute(delete(CharacterClipSlot).where(CharacterClipSlot.clip_id == clip.id))
    await db.execute(delete(CharacterClipTrigger).where(CharacterClipTrigger.clip_id == clip.id))
    for slot in slots:
        db.add(
            CharacterClipSlot(
                clip_id=clip.id,
                play_type=slot["play_type"],
                mood_from=slot.get("mood_from"),
                label=slot.get("label"),
                icon=slot.get("icon"),
                sort_order=slot.get("sort_order"),
                is_active=bool(slot.get("is_active", True)),
            )
        )
    for value in triggers:
        db.add(CharacterClipTrigger(clip_id=clip.id, value=value))
    await db.flush()
    return clip


def _select_clips(character_id: int):
    return (
        select(CharacterClip, FileStore)
        .join(Media, Media.id == CharacterClip.media_id)
        .join(
            FileStore,
            (FileStore.media_id == Media.id) & (FileStore.variant_type == ORIGINAL),
        )
        .options(selectinload(CharacterClip.slots), selectinload(CharacterClip.triggers))
        .where(CharacterClip.character_id == character_id)
    )


async def list_clips(
    db: AsyncSession, character_id: int, *, status: str | None = None
) -> list[tuple[CharacterClip, FileStore]]:
    """(CharacterClip, FileStore) 튜플을 clip_key 순으로 반환. 슬롯·트리거는 eager-load."""
    stmt = _select_clips(character_id)
    if status is not None:
        stmt = stmt.where(CharacterClip.status == status)
    rows = await db.execute(stmt.order_by(CharacterClip.clip_key, CharacterClip.id))
    return list(rows.all())


async def get_clip(db: AsyncSession, character_id: int, clip_key: str) -> CharacterClip | None:
    return await db.scalar(
        select(CharacterClip).where(
            CharacterClip.character_id == character_id,
            CharacterClip.clip_key == clip_key,
        )
    )


async def set_reverse_variant(
    db: AsyncSession, *, media_id: int, key: str, size: int
) -> FileStore:
    """역재생본 file_store 행을 만들거나 갱신한다(같은 media에 variant 하나만 유지)."""
    fs = await db.scalar(
        select(FileStore).where(
            FileStore.media_id == media_id, FileStore.variant_type == REVERSE
        )
    )
    if fs is None:
        fs = FileStore(media_id=media_id, variant_type=REVERSE, key=key, size_byte=size)
        db.add(fs)
    fs.key = key
    fs.size_byte = size
    await db.flush()
    return fs


async def reverse_urls(db: AsyncSession, character_id: int) -> dict[int, str]:
    """media_id -> 역재생본 URL. 역재생 variant가 있는 클립만 담긴다."""
    rows = await db.execute(
        select(FileStore.media_id, FileStore.key)
        .join(CharacterClip, CharacterClip.media_id == FileStore.media_id)
        .where(
            CharacterClip.character_id == character_id,
            FileStore.variant_type == REVERSE,
        )
    )
    return {media_id: storage.public_url(key) for media_id, key in rows.all()}


async def call_clips(db: AsyncSession, character_id: int) -> dict:
    """통화 재생용 클립을 play_type별로 묶어서 반환한다.

    - idle: {무드: [클립]}  (무드 미지정은 ClipMood.DEFAULT)
    - speaking / reaction / followup / action: 목록
    live 상태이고 슬롯이 활성인 것만 노출한다.
    """
    rows = await list_clips(db, character_id, status=ClipStatus.LIVE)
    reverses = await reverse_urls(db, character_id)

    idle: dict[str, list[dict]] = {}
    grouped: dict[str, list[dict]] = {
        ClipPlayType.SPEAKING: [],
        ClipPlayType.REACTION: [],
        ClipPlayType.FOLLOWUP: [],
        ClipPlayType.ACTION: [],
    }

    for clip, fs in rows:
        url = storage.public_url(fs.key)
        triggers = [t.value for t in clip.triggers]
        for slot in clip.slots:
            if not slot.is_active:
                continue
            item = {
                "clip_key": clip.clip_key,
                "url": url,
                "reverse_url": reverses.get(clip.media_id),
                "title": clip.title,
                "description": clip.description,
                "mood": clip.mood,
                "triggers": triggers,
            }
            if slot.play_type == ClipPlayType.IDLE:
                idle.setdefault(clip.mood or ClipMood.DEFAULT, []).append(item)
            elif slot.play_type == ClipPlayType.SPEAKING:
                grouped[ClipPlayType.SPEAKING].append({**item, "mood_from": slot.mood_from})
            elif slot.play_type == ClipPlayType.ACTION:
                grouped[ClipPlayType.ACTION].append(
                    {**item, "label": slot.label, "icon": slot.icon, "sort_order": slot.sort_order}
                )
            elif slot.play_type in grouped:
                grouped[slot.play_type].append(item)

    grouped[ClipPlayType.ACTION].sort(key=lambda a: (a["sort_order"] is None, a["sort_order"]))
    return {
        "character_id": character_id,
        "idle": idle,
        "speaking": grouped[ClipPlayType.SPEAKING],
        "reaction": grouped[ClipPlayType.REACTION],
        "followup": grouped[ClipPlayType.FOLLOWUP],
        "action": grouped[ClipPlayType.ACTION],
    }


async def delete_clip(db: AsyncSession, character_id: int, clip_key: str) -> str | None:
    """자산과 딸린 슬롯·트리거·file_store·media를 지운다. 지웠으면 S3 key를 반환한다."""
    row = await db.execute(
        _select_clips(character_id).where(CharacterClip.clip_key == clip_key)
    )
    found = row.first()
    if found is None:
        return None
    clip, fs = found
    key = fs.key
    media_id = clip.media_id
    await db.delete(clip)
    await db.execute(delete(FileStore).where(FileStore.media_id == media_id))
    await db.execute(delete(Media).where(Media.id == media_id))
    await db.flush()
    return key
