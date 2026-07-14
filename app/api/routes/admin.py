import logging
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, UploadFile, status
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import HTMLResponse

from app.api.deps import require_admin
from app.api.schemas.admin import (
    AdminLoginRequest,
    AdminTokenResponse,
    DeleteResponse,
    ImageItem,
    ImageListResponse,
    ImageUploadResponse,
)
from app.services import storage
from app.services.auth import create_admin_token, verify_admin_password

logger = logging.getLogger("dokilabs.admin")

router = APIRouter(prefix="/api/v1/admin", tags=["admin"])

MAX_UPLOAD_BYTES = 20 * 1024 * 1024  # 20MB
ALLOWED_IMAGE_TYPES = {"image/png", "image/jpeg", "image/gif", "image/webp"}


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


@router.get("/images", response_model=ImageListResponse, dependencies=[Depends(require_admin)])
async def list_images():
    _storage_guard()
    try:
        items = await run_in_threadpool(storage.list_images)
    except storage.StorageError as exc:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)) from exc
    return ImageListResponse(items=[ImageItem(**i) for i in items], count=len(items))


@router.post("/images", response_model=ImageUploadResponse, dependencies=[Depends(require_admin)])
async def upload_image(file: UploadFile):
    _storage_guard()

    if file.content_type not in ALLOWED_IMAGE_TYPES:
        raise HTTPException(
            status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
            detail=f"지원하지 않는 형식입니다: {file.content_type}",
        )

    content = await file.read()
    if len(content) > MAX_UPLOAD_BYTES:
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail="파일이 너무 큽니다(최대 20MB).",
        )

    try:
        result = await run_in_threadpool(
            storage.upload_image,
            content=content,
            filename=file.filename or "upload",
            content_type=file.content_type,
        )
    except storage.StorageError as exc:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)) from exc

    logger.info("admin image uploaded | key=%s", result["key"])
    return ImageUploadResponse(**result)


@router.delete("/images", response_model=DeleteResponse, dependencies=[Depends(require_admin)])
async def delete_image(key: str):
    _storage_guard()
    if not key.strip():
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="key가 필요합니다.")
    try:
        await run_in_threadpool(storage.delete_object, key)
    except storage.StorageError as exc:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)) from exc
    logger.info("admin image deleted | key=%s", key)
    return DeleteResponse(deleted=True, key=key)


# ---- 관리자 페이지(HTML) ----
page_router = APIRouter(tags=["admin"])
_ADMIN_HTML = Path(__file__).resolve().parents[2] / "static" / "admin.html"


@page_router.get("/admin", response_class=HTMLResponse, include_in_schema=False)
def admin_page():
    return HTMLResponse(_ADMIN_HTML.read_text(encoding="utf-8"))
