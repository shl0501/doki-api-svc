"""캐릭터 원장 CRUD — 백오피스 전용. 페르소나 본문은 chat-svc 소유라 여기 없다."""
from __future__ import annotations

import logging

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.models.character.character import Character
from app.models.media.voice import Voice

logger = logging.getLogger("dokilabs.admin")

#: "값을 안 줬다"와 "None으로 지워라"를 구분하는 sentinel.
UNSET: object = object()

_MUTABLE_FIELDS = (
    "name", "handle", "gender", "age", "description", "job",
    "height", "hobby", "likes", "tmi", "chat_character_id", "voice_id",
)


async def list_characters(db: AsyncSession) -> list[Character]:
    rows = await db.scalars(select(Character).order_by(Character.id))
    return list(rows)


async def create_character(
    db: AsyncSession, *, name: str, handle: str, voice_id: int | None = None, **fields
) -> Character:
    """원장에 행을 만든다. voice가 없으면 placeholder를 같이 만든다(시드 SQL과 같은 패턴)."""
    if voice_id is None:
        voice = Voice(description=f"{handle} default voice")
        db.add(voice)
        await db.flush()
        voice_id = voice.id
    row = Character(name=name, handle=handle, voice_id=voice_id, **fields)
    db.add(row)
    await db.flush()
    logger.info("admin character created | id=%s handle=%s", row.id, handle)
    return row


async def update_character(db: AsyncSession, character_id: int, **fields) -> Character | None:
    row = await db.get(Character, character_id)
    if row is None:
        return None
    for key in _MUTABLE_FIELDS:
        value = fields.get(key, UNSET)
        if value is not UNSET:
            setattr(row, key, value)
    await db.flush()
    logger.info("admin character updated | id=%s", character_id)
    return row


async def verify_chat_slug(slug: str) -> bool | None:
    """chat-svc 카탈로그에 이 슬러그가 발행돼 있는가.

    True/False 는 200/그 외 응답. None 은 검증 불가(미설정 또는 호출 실패) —
    저장을 막지 않는다. 둘의 구분은 로그만으로 한다.
    """
    settings = get_settings()
    base = (settings.chat_svc_base_url or "").strip()
    if not base:
        logger.warning("admin slug verify skipped (chat-svc 미설정) | slug=%s", slug)
        return None
    headers = {
        "X-User-Id": "admin-slug-check",
        "X-RQC-Internal-Token": settings.chat_svc_internal_token,
    }
    try:
        async with httpx.AsyncClient(timeout=settings.chat_svc_timeout_seconds) as client:
            res = await client.get(f"{base.rstrip('/')}/v1/characters/{slug}", headers=headers)
        return res.status_code == 200
    except Exception:  # noqa: BLE001 — 검증 실패는 저장 차단이 아니라 경고
        logger.warning("admin slug verify failed | slug=%s", slug, exc_info=True)
        return None
