import logging
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile, status
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import HTMLResponse
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import require_admin
from app.api.schemas.admin import (
    AdminLoginRequest,
    AdminTokenResponse,
    DeleteResponse,
    MediaAsset,
    MediaListResponse,
    MediaUploadResponse,
    UpdateVideoRequest,
)
from app.db.base import Base
from app.db.session import get_db
from app.services import storage
from app.services.auth import create_admin_token, verify_admin_password
from app.services.character import media as media_service
from app.services.character import video as video_service

logger = logging.getLogger("dokilabs.admin")

router = APIRouter(prefix="/api/v1/admin", tags=["admin"])

MAX_UPLOAD_BYTES = 50 * 1024 * 1024  # 50MB
ALLOWED_IMAGE_TYPES = {"image/png", "image/jpeg", "image/gif", "image/webp"}
ALLOWED_VIDEO_TYPES = {"video/mp4", "video/quicktime", "video/webm"}
ALLOWED_UPLOAD_TYPES = ALLOWED_IMAGE_TYPES | ALLOWED_VIDEO_TYPES

# 이 카테고리로 올리면 파일(S3) + character_video 카탈로그(DB, 설명·트리거 포함)로 기록된다.
CATALOG_CATEGORIES = {"reactions", "chat", "calls"}
# 이 카테고리는 character_media(usage_type=category, content_order 순서)로 기록된다.
PROFILE_CATEGORIES = {"profile"}
# 나머지(shorts·gallery)는 아직 S3 저장만 한다.


def _split_triggers(raw: str | None) -> list[str]:
    """쉼표로 구분된 트리거 문자열을 중복 제거해 리스트로. 빈 값 무시."""
    if not raw:
        return []
    seen: list[str] = []
    for part in raw.split(","):
        v = part.strip()
        if v and v not in seen:
            seen.append(v)
    return seen


@router.post("/login", response_model=AdminTokenResponse)
def admin_login(body: AdminLoginRequest):
    if not verify_admin_password(body.password):
        logger.warning("admin login failed")
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="비밀번호가 올바르지 않습니다.",
            headers={"WWW-Authenticate": "Bearer"},
        )
    logger.info("admin login success")
    return AdminTokenResponse(access_token=create_admin_token())


def _storage_guard():
    if not storage.s3_enabled():
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="이미지 저장소(S3)가 설정되지 않았습니다. .env의 AWS_* 값을 확인하세요.",
        )


def _check_category(category: str) -> str:
    if category not in storage.CATEGORIES:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"category는 {list(storage.CATEGORIES)} 중 하나여야 합니다.",
        )
    return category


@router.get(
    "/characters/{character_id}/media",
    response_model=MediaListResponse,
    dependencies=[Depends(require_admin)],
)
async def list_media(
    character_id: int,
    category: str | None = None,
    db: AsyncSession = Depends(get_db),
):
    """캐릭터의 미디어 목록. category 지정 시 해당 용도만.

    카탈로그 카테고리(reactions·chat·calls)는 DB(character_video)에서 설명과 함께 조회한다.
    """
    _storage_guard()
    if category is not None:
        _check_category(category)

    if category in CATALOG_CATEGORIES:
        rows = await video_service.list_videos(db, character_id, category)
        items = [
            MediaAsset(
                character_id=character_id,
                category=category,
                asset_id=storage.asset_id_from_key(key) or "",
                url=storage.public_url(key),
                description=cv.description,
                triggers=[t.value for t in cv.triggers],
                emotion=cv.emotion,
                intent=cv.intent,
                last_modified=cv.created_at.isoformat() if cv.created_at else None,
            )
            for cv, key in rows
        ]
        return MediaListResponse(items=items, count=len(items))

    if category in PROFILE_CATEGORIES:
        rows = await media_service.list_media_links(db, character_id, category)
        items = [
            MediaAsset(
                character_id=character_id,
                category=category,
                asset_id=storage.asset_id_from_key(key) or "",
                url=storage.public_url(key),
                content_order=cm.content_order,
            )
            for cm, key in rows
        ]
        return MediaListResponse(items=items, count=len(items))

    try:
        items = await run_in_threadpool(storage.list_assets, character_id, category)
    except storage.StorageError as exc:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)) from exc
    return MediaListResponse(items=[MediaAsset(**i) for i in items], count=len(items))


@router.post(
    "/characters/{character_id}/media",
    response_model=MediaUploadResponse,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_admin)],
)
async def upload_media(
    character_id: int,
    category: str = Form(...),
    file: UploadFile = File(...),
    description: str | None = Form(None),
    trigger: str | None = Form(None),
    emotion: str | None = Form(None),
    intent: str | None = Form(None),
    db: AsyncSession = Depends(get_db),
):
    """캐릭터의 특정 용도(category)로 미디어 업로드.

    카탈로그 카테고리(reactions·chat·calls)면 설명·메타를 받아 character_video로 함께 기록한다.
    """
    _storage_guard()
    _check_category(category)

    if file.content_type not in ALLOWED_UPLOAD_TYPES:
        raise HTTPException(
            status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
            detail=f"지원하지 않는 형식입니다: {file.content_type}",
        )

    content = await file.read()
    if len(content) > MAX_UPLOAD_BYTES:
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail="파일이 너무 큽니다(최대 50MB).",
        )

    is_catalog = category in CATALOG_CATEGORIES
    is_profile = category in PROFILE_CATEGORIES
    if (is_catalog or is_profile) and not await video_service.character_exists(db, character_id):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"존재하지 않는 캐릭터입니다: {character_id}",
        )

    try:
        result = await run_in_threadpool(
            storage.upload,
            character_id=character_id,
            category=category,
            content=content,
            filename=file.filename or "upload",
            content_type=file.content_type,
        )
    except storage.StorageError as exc:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)) from exc

    is_video = file.content_type in ALLOWED_VIDEO_TYPES
    video_id = None
    content_order = None
    trigger_list = _split_triggers(trigger)
    if is_catalog:
        cv = await video_service.create_video(
            db,
            character_id=character_id,
            context=category,
            key=result["key"],
            size=len(content),
            is_video=is_video,
            description=description,
            triggers=trigger_list,
            emotion=emotion,
            intent=intent,
        )
        await db.commit()
        video_id = cv.id
    elif is_profile:
        cm = await media_service.create_media_link(
            db,
            character_id=character_id,
            usage_type=category,
            key=result["key"],
            size=len(content),
            is_video=is_video,
        )
        await db.commit()
        content_order = cm.content_order

    logger.info(
        "admin media uploaded | character=%s category=%s key=%s video_id=%s order=%s",
        character_id, category, result["key"], video_id, content_order,
    )
    return MediaUploadResponse(
        **result, video_id=video_id, description=description,
        triggers=trigger_list if is_catalog else [], content_order=content_order,
    )


@router.delete(
    "/characters/{character_id}/media/{asset_id}",
    response_model=DeleteResponse,
    dependencies=[Depends(require_admin)],
)
async def delete_media(
    character_id: int,
    asset_id: str,
    category: str,
    db: AsyncSession = Depends(get_db),
):
    """캐릭터의 특정 미디어(assetId) 삭제. 하위 variant 전부 제거.

    카탈로그 카테고리면 character_video·media·file_store 행도 함께 삭제한다.
    """
    _storage_guard()
    _check_category(category)
    try:
        removed = await run_in_threadpool(storage.delete_asset, character_id, category, asset_id)
    except storage.StorageError as exc:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)) from exc

    db_removed = 0
    if category in CATALOG_CATEGORIES:
        prefix = storage.asset_prefix(character_id, category, asset_id)
        db_removed = await video_service.delete_video_by_key_prefix(db, prefix)
        await db.commit()
    elif category in PROFILE_CATEGORIES:
        prefix = storage.asset_prefix(character_id, category, asset_id)
        db_removed = await media_service.delete_media_link_by_key_prefix(db, prefix)
        await db.commit()

    logger.info("admin media deleted | character=%s category=%s asset=%s s3=%s db=%s",
                character_id, category, asset_id, removed, db_removed)
    return DeleteResponse(deleted=(removed > 0 or db_removed > 0), asset_id=asset_id, removed=removed)


@router.patch(
    "/characters/{character_id}/media/{asset_id}",
    response_model=MediaAsset,
    dependencies=[Depends(require_admin)],
)
async def update_media(
    character_id: int,
    asset_id: str,
    category: str,
    body: UpdateVideoRequest,
    db: AsyncSession = Depends(get_db),
):
    """카탈로그 미디어의 설명·트리거·감정 수정(character_video)."""
    _check_category(category)
    if category not in CATALOG_CATEGORIES:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="설명·트리거는 카탈로그 카테고리(reactions·chat·calls)에서만 수정할 수 있습니다.",
        )
    triggers: list[str] = []
    for value in body.triggers:
        v = (value or "").strip()
        if v and v not in triggers:
            triggers.append(v)

    key = await video_service.update_video_by_key_prefix(
        db, storage.asset_prefix(character_id, category, asset_id),
        description=body.description, triggers=triggers, emotion=body.emotion,
    )
    if key is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="미디어를 찾을 수 없습니다.")
    await db.commit()
    logger.info("admin media updated | character=%s category=%s asset=%s", character_id, category, asset_id)
    return MediaAsset(
        character_id=character_id, category=category, asset_id=asset_id,
        url=storage.public_url(key), description=body.description,
        triggers=triggers, emotion=body.emotion,
    )


# ---- DB 뷰어 (관리자 전용, 읽기 전용) ----
def _serialize(v):
    if v is None or isinstance(v, (bool, int, float, str)):
        return v
    if isinstance(v, (datetime, date)):
        return v.isoformat()
    if isinstance(v, Decimal):
        return float(v)
    return str(v)


@router.get("/db/tables", dependencies=[Depends(require_admin)])
async def db_tables(db: AsyncSession = Depends(get_db)):
    """모든 테이블 이름과 행 수."""
    out = []
    for name, table in sorted(Base.metadata.tables.items()):
        count = await db.scalar(select(func.count()).select_from(table))
        out.append({"name": name, "count": int(count or 0)})
    return {"tables": out}


@router.get("/db/tables/{name}", dependencies=[Depends(require_admin)])
async def db_table_rows(
    name: str,
    limit: int = 100,
    offset: int = 0,
    db: AsyncSession = Depends(get_db),
):
    """특정 테이블의 행 조회(읽기 전용). 테이블명은 메타데이터로 화이트리스트 검증."""
    table = Base.metadata.tables.get(name)
    if table is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="테이블을 찾을 수 없습니다.")
    limit = max(1, min(limit, 500))
    offset = max(0, offset)
    columns = [c.name for c in table.columns]
    total = await db.scalar(select(func.count()).select_from(table))
    stmt = select(table).limit(limit).offset(offset)
    pk = list(table.primary_key.columns)
    if pk:
        stmt = stmt.order_by(*pk)
    result = await db.execute(stmt)
    rows = [[_serialize(v) for v in row] for row in result.all()]
    return {
        "table": name, "columns": columns, "rows": rows,
        "total": int(total or 0), "limit": limit, "offset": offset,
    }


@router.get("/db/schema", dependencies=[Depends(require_admin)])
async def db_schema():
    """전체 테이블·컬럼·외래키 스키마(메타데이터 기반) — 관계도(ERD)용."""
    tables = []
    for name, table in sorted(Base.metadata.tables.items()):
        columns = []
        for col in table.columns:
            fk_target = None
            if col.foreign_keys:
                fk = next(iter(col.foreign_keys))
                fk_target = fk.column.table.name
            columns.append({
                "name": col.name,
                "type": str(col.type),
                "pk": bool(col.primary_key),
                "nullable": bool(col.nullable),
                "fk": fk_target,
            })
        tables.append({"name": name, "columns": columns})
    return {"tables": tables}


# ---- 관리자 페이지(HTML) — 백엔드가 개발/운영 편의로 서빙 ----
page_router = APIRouter(tags=["admin"])
_ADMIN_HTML = Path(__file__).resolve().parents[2] / "static" / "admin.html"


@page_router.get("/admin", response_class=HTMLResponse, include_in_schema=False)
def admin_page():
    return HTMLResponse(_ADMIN_HTML.read_text(encoding="utf-8"))
