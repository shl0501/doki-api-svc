from sqlalchemy import ColumnElement, and_, or_, select, true
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.character.character import Character
from app.models.character.character_profile_card import CharacterProfileCard
from app.services import app_settings
from app.services.character.category import in_category
from app.services.common.cursor import encode_cursor
from app.services.content_access import audience_filter
from app.services.content_segments import hidden_content


async def listed_filter(
    db: AsyncSession, *, web: bool, member_id: int | None
) -> ColumnElement[bool]:
    """목록·탐색·검색에 올릴 캐릭터 조건.

    앱: 켠 캐릭터(`is_active`) 중 `character.hidden_ids` 에 없는 것. 바뀌지 않았다.
    웹: `is_active` 를 보지 않는다 — 등록만 하고 아직 켜지 않은 새 캐릭터도 띄운다
    (2026-10-10 사용자). 일부러 내린 캐릭터는 `character.hidden_ids` 로 웹에서도 감춘다.
    노출만이다 — 통화는 `availability.call_enabled_for_client` 가 판정한다.
    성인 등급은 `audience_filter` 가 따로 정한다.
    회원 무리별 노출(`content.segments`)은 `member_id` 로 가른다 — 로그인 전 요청은 None 이다.
    """
    condition: ColumnElement[bool] = true() if web else Character.is_active.is_(True)
    # 내렸거나 자산이 덜 준비된 캐릭터는 목록·검색에서 뺀다(`character.hidden_ids`).
    hidden = await app_settings.get(db, app_settings.HIDDEN_CHARACTER_IDS)
    if hidden:
        condition = and_(condition, Character.id.notin_(hidden))
    segmented = (await hidden_content(db, member_id)).character_ids
    if segmented:
        condition = and_(condition, Character.id.notin_(segmented))
    return condition


async def list_characters(
    db: AsyncSession,
    *,
    query: str | None = None,
    locale: str = "ko",
    cursor_id: int | None = None,
    limit: int = 20,
    adult: bool = False,
    web: bool = False,
    category: str | None = None,
    newest_first: bool = False,
    member_id: int | None,
) -> tuple[list[Character], str | None]:
    stmt = select(Character).where(
        await listed_filter(db, web=web, member_id=member_id), audience_filter(adult=adult)
    )
    if query:
        like = f"%{query}%"
        translated = (
            select(CharacterProfileCard.character_id)
            .where(
                CharacterProfileCard.character_id == Character.id,
                CharacterProfileCard.locale == locale,
                or_(CharacterProfileCard.name.ilike(like), CharacterProfileCard.description.ilike(like)),
            )
            .exists()
        )
        stmt = stmt.where(or_(
            Character.name.ilike(like), Character.handle.ilike(like),
            Character.description.ilike(like), translated,
        ))
    if category:
        stmt = stmt.where(in_category(category))
    if newest_first:
        # 홈 '새로 온 순'. 캐릭터에는 등록 시각 칸이 없어 id(나중에 들어온 쪽이 큼)로 줄 세운다.
        if cursor_id is not None:
            stmt = stmt.where(Character.id < cursor_id)
        stmt = stmt.order_by(Character.id.desc()).limit(limit + 1)
    else:
        if cursor_id is not None:
            stmt = stmt.where(Character.id > cursor_id)
        stmt = stmt.order_by(Character.id).limit(limit + 1)

    rows = list(await db.scalars(stmt))
    next_cursor = None
    if len(rows) > limit:
        rows = rows[:limit]
        next_cursor = encode_cursor({"id": rows[-1].id})
    return rows, next_cursor
