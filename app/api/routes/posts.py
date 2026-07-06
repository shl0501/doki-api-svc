from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_optional_member_id
from app.api.schemas.post import FileItem, MediaItem, PostItem, PostListResponse
from app.db.session import get_db
from app.services.post import character_exists, decode_cursor, get_liked_set, get_posts

router = APIRouter(prefix="/api/v1", tags=["posts"])


def _build_items(posts, liked_ids: set[int]) -> list[PostItem]:
    items = []
    for post in posts:
        media = []
        for pm in sorted(post.media_links, key=lambda x: x.content_order or 0):
            files = [
                FileItem(
                    variant_type=fs.variant_type,
                    key=fs.key,
                    width=fs.width,
                    height=fs.height,
                )
                for fs in pm.media.file_stores
            ]
            media.append(
                MediaItem(
                    media_id=pm.media_id,
                    media_type=pm.media.media_type,
                    content_order=pm.content_order,
                    files=files,
                )
            )
        items.append(
            PostItem(
                id=post.id,
                character_id=post.character_id,
                character_name=post.character.name if post.character else None,
                content=post.content,
                type=post.type,
                visibility=post.visibility,
                likes=post.likes,
                liked=post.id in liked_ids,
                created_at=post.created_at,
                media=media,
            )
        )
    return items


@router.get("/posts", response_model=PostListResponse)
async def list_feed(
    filter: Annotated[str, Query(pattern="^(all|follow)$")] = "all",
    cursor: str | None = None,
    limit: Annotated[int, Query(ge=1, le=50)] = 20,
    db: AsyncSession = Depends(get_db),
    member_id: int | None = Depends(get_optional_member_id),
):
    if filter == "follow" and member_id is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="팔로우 피드는 로그인이 필요합니다.",
            headers={"WWW-Authenticate": "Bearer"},
        )

    cursor_payload = decode_cursor(cursor) if cursor else None

    posts, next_cursor = await get_posts(
        db,
        follow_member_id=member_id if filter == "follow" else None,
        cursor_payload=cursor_payload,
        limit=limit,
    )

    liked_ids: set[int] = set()
    if member_id and posts:
        liked_ids = await get_liked_set(db, member_id, [p.id for p in posts])

    return PostListResponse(
        items=_build_items(posts, liked_ids),
        next_cursor=next_cursor,
    )


@router.get("/characters/{character_id}/posts", response_model=PostListResponse)
async def list_character_posts(
    character_id: int,
    cursor: str | None = None,
    limit: Annotated[int, Query(ge=1, le=50)] = 20,
    db: AsyncSession = Depends(get_db),
    member_id: int | None = Depends(get_optional_member_id),
):
    if not await character_exists(db, character_id):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="캐릭터를 찾을 수 없습니다.",
        )

    cursor_payload = decode_cursor(cursor) if cursor else None

    posts, next_cursor = await get_posts(
        db,
        character_id=character_id,
        cursor_payload=cursor_payload,
        limit=limit,
    )

    liked_ids: set[int] = set()
    if member_id and posts:
        liked_ids = await get_liked_set(db, member_id, [p.id for p in posts])

    return PostListResponse(
        items=_build_items(posts, liked_ids),
        next_cursor=next_cursor,
    )
