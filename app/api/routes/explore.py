from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_required_member_id
from app.api.schemas.explore import (
    ExploreCharacter,
    ExploreResponse,
    SwipeRequest,
    SwipeResponse,
)
from app.api.deps import get_optional_member_id
from app.api.content_locale import resolve_content_locale
from app.models.member.content_locale import ContentLocale
from app.db.session import get_db
from app.services import moderation
from app.services.character import relationship
from app.services.character.explore import list_explore, record_swipe
from app.services.client_platform import client_is_web
from app.services.common.cursor import decode_cursor
from app.services.content_access import viewer_lists_adult
from app.api.content_access import require_character

router = APIRouter(prefix="/api/v1", tags=["explore"])


@router.get("/explore", response_model=ExploreResponse)
async def explore_feed(
    cursor: str | None = None,
    limit: Annotated[int, Query(ge=1, le=50)] = 20,
    locale: ContentLocale | None = Query(
        None, description="태그 언어. 없으면 회원의 콘텐츠 언어, 비로그인이면 ko"
    ),
    db: AsyncSession = Depends(get_db),
    member_id: int | None = Depends(get_optional_member_id),
):
    """탐색 탭 피드. explore_video를 가진 캐릭터를 프로필 영상·신상·태그와 함께 반환.

    웹(`X-Client-Platform: web`)은 켜지 않은 새 캐릭터와 탐색 영상이 없는 캐릭터도
    싣는다. `character.hidden_ids` 는 웹도 뺀다. 웹의 `call_enabled` 는 대화 생성이
    활성화된 캐릭터에 한해 통화 플래그를 완화한다. 앱 응답은 그대로다.

    관계 단계를 같이 싣는다. 앱의 단계 캐시가 대화방 목록으로만 채워져서,
    채팅한 적 없는 캐릭터는 여자친구여도 잠겨 보였다 — 탐색에서 바로
    통화 도전으로 가는 경로가 그 구멍을 밟는다.

    `tags` 는 프로필 카드의 언어별 해시태그다(요청 언어 → 한국어 카드 → 탐색 영상의
    media_tag). 이름·소개 같은 신상은 아직 번역을 읽지 않는다.
    """
    cursor_id = decode_cursor(cursor)["id"] if cursor else None
    blocked = await moderation.blocked_character_ids(db, member_id)
    cards, next_cursor = await list_explore(
        db,
        cursor_id=cursor_id,
        limit=limit,
        excluded_character_ids=blocked,
        adult=viewer_lists_adult(),
        locale=await resolve_content_locale(db, locale, member_id),
        web=client_is_web(),
    )
    stages = await relationship.get_stages(
        db, member_id=member_id, character_ids=[c["id"] for c in cards]
    )
    return ExploreResponse(
        characters=[
            ExploreCharacter(**c, stage=stages.get(c["id"], 0)) for c in cards
        ],
        next_cursor=next_cursor,
    )


@router.post("/explore/{character_id}/swipe", response_model=SwipeResponse)
async def swipe_character(
    character_id: int,
    body: SwipeRequest,
    db: AsyncSession = Depends(get_db),
    member_id: int = Depends(get_required_member_id),
):
    """탐색 스와이프 기록(defer·reject). 로그인 필요."""
    await require_character(db, character_id=character_id, member_id=member_id)
    ok = await record_swipe(
        db, member_id=member_id, character_id=character_id, action=body.action
    )
    if not ok:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="캐릭터를 찾을 수 없습니다."
        )
    await db.commit()
    return SwipeResponse(character_id=character_id, action=body.action)
