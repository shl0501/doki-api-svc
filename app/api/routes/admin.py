import logging
from pathlib import Path

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile, status
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import HTMLResponse

from app.api.deps import require_admin
from app.api.schemas.admin import (
    AdminLoginRequest,
    AdminTokenResponse,
    DeleteResponse,
    MediaAsset,
    MediaListResponse,
    MediaUploadResponse,
)
from app.services import storage
from app.services.auth import create_admin_token, verify_admin_password

logger = logging.getLogger("dokilabs.admin")

router = APIRouter(prefix="/api/v1/admin", tags=["admin"])

MAX_UPLOAD_BYTES = 50 * 1024 * 1024  # 50MB
ALLOWED_IMAGE_TYPES = {"image/png", "image/jpeg", "image/gif", "image/webp"}
ALLOWED_VIDEO_TYPES = {"video/mp4", "video/quicktime", "video/webm"}
ALLOWED_UPLOAD_TYPES = ALLOWED_IMAGE_TYPES | ALLOWED_VIDEO_TYPES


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
async def list_media(character_id: int, category: str | None = None):
    """캐릭터의 미디어 목록. category 지정 시 해당 용도만."""
    _storage_guard()
    if category is not None:
        _check_category(category)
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
):
    """캐릭터의 특정 용도(category)로 미디어 업로드."""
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

    logger.info("admin media uploaded | character=%s category=%s key=%s",
                character_id, category, result["key"])
    return MediaUploadResponse(**result)


@router.delete(
    "/characters/{character_id}/media/{asset_id}",
    response_model=DeleteResponse,
    dependencies=[Depends(require_admin)],
)
async def delete_media(character_id: int, asset_id: str, category: str):
    """캐릭터의 특정 미디어(assetId) 삭제. 하위 variant 전부 제거."""
    _storage_guard()
    _check_category(category)
    try:
        removed = await run_in_threadpool(storage.delete_asset, character_id, category, asset_id)
    except storage.StorageError as exc:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)) from exc
    logger.info("admin media deleted | character=%s category=%s asset=%s removed=%s",
                character_id, category, asset_id, removed)
    return DeleteResponse(deleted=removed > 0, asset_id=asset_id, removed=removed)


# ---- 관리자 페이지(HTML) — 백엔드가 개발/운영 편의로 서빙 ----
page_router = APIRouter(tags=["admin"])
_ADMIN_HTML = Path(__file__).resolve().parents[2] / "static" / "admin.html"


@page_router.get("/admin", response_class=HTMLResponse, include_in_schema=False)
def admin_page():
    return HTMLResponse(_ADMIN_HTML.read_text(encoding="utf-8"))
