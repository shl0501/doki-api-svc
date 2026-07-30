import json
import logging
import re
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
from app.api.schemas.clip import (
    ClipDeleteResponse,
    ClipItem,
    ClipListResponse,
    ClipSlotItem,
)
from app.db.base import Base
from app.db.session import get_db
from app.models.character.character_clip import ClipMood, ClipPlayType, ClipStatus
from app.models.character.character_media import ProfileUsage
from app.models.video.character_video import CallVideoType
from app.services import storage
from app.services.auth import create_admin_token, verify_admin_password
from app.services.character import action as action_service
from app.services.character import clip as clip_service
from app.services.character import media as media_service
from app.services.character import video as video_service
from app.services import gallery as gallery_service
from app.services.media import tags as tag_service
from app.api.schemas.action import CharacterActionItem, CharacterActionListResponse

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


def _split_csv(raw: str | None) -> list[str]:
    """쉼표로 구분된 문자열을 중복 제거해 리스트로. 빈 값 무시(트리거·태그 공통)."""
    if not raw:
        return []
    seen: list[str] = []
    for part in raw.split(","):
        v = part.strip()
        if v and v not in seen:
            seen.append(v)
    return seen


# 하위 호환 별칭.
_split_triggers = _split_csv


def _resolve_profile_usage(usage_type: str | None, is_video: bool) -> str:
    """프로필 업로드의 usage_type을 확정한다.

    미지정이면 media 종류로 유추(영상→explore_video, 이미지→profile_photo).
    지정되면 허용값·media 종류 일치를 검증한다.
    """
    if usage_type is None:
        return ProfileUsage.EXPLORE_VIDEO if is_video else ProfileUsage.PROFILE_PHOTO
    if usage_type not in ProfileUsage.ALL:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"usage_type은 {sorted(ProfileUsage.ALL)} 중 하나여야 합니다.",
        )
    if usage_type == ProfileUsage.EXPLORE_VIDEO and not is_video:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="explore_video는 영상 파일이어야 합니다.",
        )
    if usage_type == ProfileUsage.PROFILE_PHOTO and is_video:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="profile_photo는 이미지 파일이어야 합니다.",
        )
    return usage_type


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
                play_type=cv.play_type,
                mood_from=cv.mood_from,
                last_modified=cv.created_at.isoformat() if cv.created_at else None,
            )
            for cv, key in rows
        ]
        return MediaListResponse(items=items, count=len(items))

    if category in PROFILE_CATEGORIES:
        rows = await media_service.list_media_links(
            db, character_id, ProfileUsage.ALL
        )
        tag_map = await tag_service.tags_for_media_ids(
            db, [cm.media_id for cm, _ in rows]
        )
        items = [
            MediaAsset(
                character_id=character_id,
                category=category,
                asset_id=storage.asset_id_from_key(key) or "",
                url=storage.public_url(key),
                content_order=cm.content_order,
                usage_type=cm.usage_type,
                tags=tag_map.get(cm.media_id, []),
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
    usage_type: str | None = Form(None),
    play_type: str | None = Form(None),
    mood_from: str | None = Form(None),
    tags: str | None = Form(None),
    db: AsyncSession = Depends(get_db),
):
    """캐릭터의 특정 용도(category)로 미디어 업로드.

    카탈로그 카테고리(reactions·chat·calls)면 설명·메타를 받아 character_video로 함께 기록한다.
    profile이면 usage_type(explore_video|profile_photo)으로 슬롯을 구분하고, tags(쉼표 구분)로
    추천용 태그를 media에 붙인다.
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
    if play_type is not None and play_type not in CallVideoType.ALL:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"play_type은 {sorted(CallVideoType.ALL)} 중 하나여야 합니다.",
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
    resolved_usage = None
    tag_names: list[str] = []
    trigger_list = _split_csv(trigger)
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
            play_type=play_type,
            mood_from=mood_from,
        )
        await db.commit()
        video_id = cv.id
    elif is_profile:
        resolved_usage = _resolve_profile_usage(usage_type, is_video)
        cm = await media_service.create_media_link(
            db,
            character_id=character_id,
            usage_type=resolved_usage,
            key=result["key"],
            size=len(content),
            is_video=is_video,
        )
        await db.flush()
        tag_names = await tag_service.set_media_tags(db, cm.media_id, _split_csv(tags))
        await db.commit()
        content_order = cm.content_order

    logger.info(
        "admin media uploaded | character=%s category=%s key=%s video_id=%s order=%s usage=%s tags=%s",
        character_id, category, result["key"], video_id, content_order, resolved_usage, tag_names,
    )
    return MediaUploadResponse(
        **result, video_id=video_id, description=description,
        triggers=trigger_list if is_catalog else [], content_order=content_order,
        usage_type=resolved_usage, tags=tag_names,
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
        play_type=body.play_type, mood_from=body.mood_from,
    )
    if key is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="미디어를 찾을 수 없습니다.")
    await db.commit()
    logger.info("admin media updated | character=%s category=%s asset=%s", character_id, category, asset_id)
    return MediaAsset(
        character_id=character_id, category=category, asset_id=asset_id,
        url=storage.public_url(key), description=body.description,
        triggers=triggers, emotion=body.emotion, play_type=body.play_type,
        mood_from=body.mood_from,
    )


# ---- 캐릭터 고유 행동(character_action) — 유저 클릭 발동 (ADR-0013) ----
def _action_item(a, key: str) -> CharacterActionItem:
    return CharacterActionItem(
        id=a.id,
        label=a.label,
        icon=a.icon,
        description=a.description,
        sort_order=a.sort_order,
        is_active=a.is_active,
        url=storage.public_url(key),
        asset_id=storage.asset_id_from_key(key),
    )


@router.get(
    "/characters/{character_id}/actions",
    response_model=CharacterActionListResponse,
    dependencies=[Depends(require_admin)],
)
async def list_actions(character_id: int, db: AsyncSession = Depends(get_db)):
    """캐릭터 고유 행동 목록(순서대로)."""
    rows = await action_service.list_actions(db, character_id)
    items = [_action_item(a, key) for a, key in rows]
    return CharacterActionListResponse(
        character_id=character_id, actions=items, count=len(items)
    )


@router.post(
    "/characters/{character_id}/actions",
    response_model=CharacterActionItem,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_admin)],
)
async def create_action(
    character_id: int,
    file: UploadFile = File(...),
    label: str = Form(...),
    icon: str | None = Form(None),
    description: str | None = Form(None),
    sort_order: int | None = Form(None),
    db: AsyncSession = Depends(get_db),
):
    """캐릭터 고유 행동 영상 업로드 + character_action 등록. 유저가 통화 화면에서 버튼으로 발동한다."""
    _storage_guard()
    if not (label or "").strip():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail="label(버튼 이름)은 필수입니다."
        )
    if not await video_service.character_exists(db, character_id):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"존재하지 않는 캐릭터입니다: {character_id}",
        )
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
            category="actions",
            content=content,
            filename=file.filename or "upload",
            content_type=file.content_type,
        )
    except storage.StorageError as exc:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)) from exc

    is_video = file.content_type in ALLOWED_VIDEO_TYPES
    action = await action_service.create_action(
        db,
        character_id=character_id,
        key=result["key"],
        size=len(content),
        is_video=is_video,
        label=label.strip(),
        icon=(icon or "").strip() or None,
        description=(description or "").strip() or None,
        sort_order=sort_order,
    )
    await db.commit()
    logger.info(
        "admin action created | character=%s label=%s key=%s",
        character_id, action.label, result["key"],
    )
    return _action_item(action, result["key"])


@router.delete(
    "/characters/{character_id}/actions/{asset_id}",
    response_model=DeleteResponse,
    dependencies=[Depends(require_admin)],
)
async def delete_action(
    character_id: int, asset_id: str, db: AsyncSession = Depends(get_db)
):
    """캐릭터 고유 행동 삭제(S3 + character_action·media·file_store)."""
    _storage_guard()
    try:
        removed = await run_in_threadpool(
            storage.delete_asset, character_id, "actions", asset_id
        )
    except storage.StorageError as exc:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)) from exc
    prefix = storage.asset_prefix(character_id, "actions", asset_id)
    db_removed = await action_service.delete_action_by_key_prefix(db, prefix)
    await db.commit()
    logger.info("admin action deleted | character=%s asset=%s", character_id, asset_id)
    return DeleteResponse(
        deleted=(removed > 0 or db_removed > 0), asset_id=asset_id, removed=removed
    )


# ---- 캐릭터 영상 자산/배치 (character_clip, ADR-0014) ----
CLIP_KEY_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,99}$")
CLIP_CATEGORY = "calls"


def _parse_clip_key(clip_key: str) -> str:
    """clip_key는 S3 폴더 이름이 되므로 소문자·숫자·_·- 만 허용한다."""
    value = (clip_key or "").strip()
    if not CLIP_KEY_RE.match(value):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="clip_key는 소문자·숫자·밑줄·하이픈만 쓸 수 있습니다(예: cheek_poke).",
        )
    return value


def _parse_json_field(raw: str | None, field: str, expected: type):
    if raw is None or not raw.strip():
        return None
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail=f"{field}가 올바른 JSON이 아닙니다."
        ) from exc
    if not isinstance(parsed, expected):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"{field}는 {expected.__name__} 형태여야 합니다.",
        )
    return parsed


def _parse_slots(
    raw: str | None, play_type: str | None, mood_from: str | None = None
) -> list[dict]:
    """slots(JSON 배열) 또는 play_type(단일) 중 하나로 배치를 받는다.

    play_type 단일 형태로 받을 때도 mood_from을 함께 실어야 한다. speaking 클립은
    'mood_from → mood' 전환이라 이 값이 빠지면 무드 전환 정보가 사라진다.
    """
    slots = _parse_json_field(raw, "slots", list)
    if slots is None:
        slots = [{"play_type": play_type, "mood_from": mood_from}] if play_type else []
    if not slots:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="play_type 또는 slots로 재생 역할을 최소 1개 지정해야 합니다.",
        )

    seen: set[str] = set()
    for slot in slots:
        if not isinstance(slot, dict):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST, detail="slots 항목은 객체여야 합니다."
            )
        pt = slot.get("play_type")
        if pt not in ClipPlayType.ALL:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"play_type은 {sorted(ClipPlayType.ALL)} 중 하나여야 합니다.",
            )
        if pt in seen:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"play_type이 중복됐습니다: {pt}",
            )
        seen.add(pt)
        if pt == ClipPlayType.ACTION and not (slot.get("label") or "").strip():
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="action 슬롯에는 label(버튼 이름)이 필요합니다.",
            )
    return slots


def _clip_item(clip, fs) -> ClipItem:
    return ClipItem(
        id=clip.id,
        clip_key=clip.clip_key,
        generation=clip.generation,
        title=clip.title,
        description=clip.description,
        mood=clip.mood,
        status=clip.status,
        source=clip.source,
        url=storage.public_url(fs.key),
        key=fs.key,
        width=fs.width,
        height=fs.height,
        duration=fs.length,
        triggers=[t.value for t in clip.triggers],
        slots=[
            ClipSlotItem(
                play_type=s.play_type,
                mood_from=s.mood_from,
                label=s.label,
                icon=s.icon,
                sort_order=s.sort_order,
                is_active=s.is_active,
            )
            for s in clip.slots
        ],
        meta=clip.meta,
    )


@router.post(
    "/characters/{character_id}/clips",
    response_model=ClipItem,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_admin)],
)
async def upload_clip(
    character_id: int,
    file: UploadFile = File(...),
    clip_key: str = Form(...),
    generation: str = Form("v1"),
    play_type: str | None = Form(None),
    slots: str | None = Form(None),
    # speaking 클립의 시작 무드(mood_from → mood 전환). play_type 단일 형태에서 쓴다.
    mood_from: str | None = Form(None),
    title: str | None = Form(None),
    description: str | None = Form(None),
    mood: str | None = Form(None),
    clip_status: str = Form(ClipStatus.DRAFT),
    source: str | None = Form(None),
    trigger: str | None = Form(None),
    width: int | None = Form(None),
    height: int | None = Form(None),
    duration: int | None = Form(None),
    meta: str | None = Form(None),
    db: AsyncSession = Depends(get_db),
):
    """영상 1편을 캐릭터 자산(character_clip)으로 등록한다.

    S3 키의 asset 폴더가 clip_key라 경로만 봐도 무슨 영상인지 알 수 있고, 같은
    clip_key·generation을 다시 올리면 파일과 행이 늘지 않고 갱신된다(ADR-0014).
    재생 역할은 slots(JSON 배열) 또는 play_type(단일)으로 지정한다.
    """
    _storage_guard()
    key_value = _parse_clip_key(clip_key)
    slot_list = _parse_slots(slots, play_type, mood_from)
    meta_dict = _parse_json_field(meta, "meta", dict)

    if mood is not None and mood not in ClipMood.ALL:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"mood는 {sorted(ClipMood.ALL)} 중 하나여야 합니다.",
        )
    if clip_status not in ClipStatus.ALL:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"status는 {sorted(ClipStatus.ALL)} 중 하나여야 합니다.",
        )
    if file.content_type not in ALLOWED_UPLOAD_TYPES:
        raise HTTPException(
            status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
            detail=f"지원하지 않는 형식입니다: {file.content_type}",
        )
    if not await video_service.character_exists(db, character_id):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"존재하지 않는 캐릭터입니다: {character_id}",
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
            category=CLIP_CATEGORY,
            content=content,
            filename=file.filename or "upload",
            content_type=file.content_type,
            asset_id=key_value,
        )
    except storage.StorageError as exc:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)) from exc

    clip = await clip_service.register_clip(
        db,
        character_id=character_id,
        clip_key=key_value,
        key=result["key"],
        size=len(content),
        is_video=file.content_type in ALLOWED_VIDEO_TYPES,
        generation=generation,
        title=title,
        description=description,
        mood=mood,
        status=clip_status,
        source=source,
        meta=meta_dict,
        width=width,
        height=height,
        duration=duration,
        slots=slot_list,
        triggers=_split_csv(trigger),
    )
    await db.commit()

    rows = await clip_service.list_clips(db, character_id)
    stored = next((r for r in rows if r[0].id == clip.id), None)
    logger.info(
        "admin clip registered | character=%s clip_key=%s slots=%s key=%s",
        character_id, key_value, [s["play_type"] for s in slot_list], result["key"],
    )
    return _clip_item(*stored)


@router.get(
    "/characters/{character_id}/clips",
    response_model=ClipListResponse,
    dependencies=[Depends(require_admin)],
)
async def list_clips(
    character_id: int,
    clip_status: str | None = None,
    db: AsyncSession = Depends(get_db),
):
    """캐릭터 영상 자산 목록. status로 draft·live·retired를 걸러 볼 수 있다."""
    if clip_status is not None and clip_status not in ClipStatus.ALL:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"status는 {sorted(ClipStatus.ALL)} 중 하나여야 합니다.",
        )
    rows = await clip_service.list_clips(db, character_id, status=clip_status)
    items = [_clip_item(clip, fs) for clip, fs in rows]
    return ClipListResponse(character_id=character_id, items=items, count=len(items))


@router.post(
    "/characters/{character_id}/gallery",
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_admin)],
)
async def upload_gallery_post(
    character_id: int,
    files: list[UploadFile] = File(...),
    caption: str | None = Form(None),
    db: AsyncSession = Depends(get_db),
):
    """캐릭터 게시글(갤러리) 1개 업로드. S3 저장 + gallery/gallery_media/media 기록.

    기존에는 S3에만 올라가고 DB에 남지 않아 프로필 게시글에 뜨지 않았다.
    """
    _storage_guard()
    if not await video_service.character_exists(db, character_id):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"존재하지 않는 캐릭터입니다: {character_id}",
        )
    uploaded: list[tuple[str, int, bool]] = []
    urls: list[str] = []
    for file in files:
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
                category="gallery",
                content=content,
                filename=file.filename or "upload",
                content_type=file.content_type,
            )
        except storage.StorageError as exc:
            raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)) from exc
        uploaded.append(
            (result["key"], len(content), file.content_type in ALLOWED_VIDEO_TYPES)
        )
        urls.append(result["url"])

    gallery = await gallery_service.create_gallery_post(
        db,
        character_id=character_id,
        files=uploaded,
        caption=(caption or "").strip() or None,
    )
    await db.commit()
    logger.info(
        "admin gallery post created | character=%s gallery_id=%s media=%s",
        character_id, gallery.id, len(urls),
    )
    return {
        "gallery_id": gallery.id,
        "character_id": character_id,
        "caption": gallery.caption,
        "urls": urls,
    }


@router.delete(
    "/characters/{character_id}/gallery/{gallery_id}",
    dependencies=[Depends(require_admin)],
)
async def delete_gallery_post(
    character_id: int,
    gallery_id: int,
    db: AsyncSession = Depends(get_db),
):
    """게시글 삭제(S3 + gallery·gallery_media·media·file_store)."""
    _storage_guard()
    keys = await gallery_service.delete_gallery_post(
        db, character_id=character_id, gallery_id=gallery_id
    )
    if keys is None:
        await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=f"게시글을 찾을 수 없습니다: {gallery_id}"
        )
    # 게시글 하나에 사진이 여러 장이라 전부 지운다.
    for key in keys:
        asset_id = storage.asset_id_from_key(key)
        if not asset_id:
            continue
        try:
            await run_in_threadpool(storage.delete_asset, character_id, "gallery", asset_id)
        except storage.StorageError as exc:
            await db.rollback()
            raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)) from exc
    await db.commit()
    logger.info("admin gallery deleted | character=%s gallery_id=%s", character_id, gallery_id)
    return {"deleted": True, "gallery_id": gallery_id}


@router.post(
    "/characters/{character_id}/clips/{clip_key}/reverse",
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_admin)],
)
async def upload_clip_reverse(
    character_id: int,
    clip_key: str,
    file: UploadFile = File(...),
    db: AsyncSession = Depends(get_db),
):
    """발화 클립의 역재생본을 같은 asset 폴더에 reverse variant로 올린다.

    통화 화면은 정재생 T초 뒤 이 파일의 (길이-T) 지점부터 이어 재생해 되감는다.
    실시간 역재생과 달리 정방향 디코딩이라 끊기지 않는다.
    """
    _storage_guard()
    key_value = _parse_clip_key(clip_key)

    clip = await clip_service.get_clip(db, character_id, key_value)
    if clip is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=f"클립을 찾을 수 없습니다: {key_value}"
        )
    if file.content_type not in ALLOWED_VIDEO_TYPES:
        raise HTTPException(
            status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
            detail=f"역재생본은 영상이어야 합니다: {file.content_type}",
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
            category=CLIP_CATEGORY,
            content=content,
            filename=file.filename or "reverse.mp4",
            content_type=file.content_type,
            asset_id=key_value,
            variant=clip_service.REVERSE,
        )
    except storage.StorageError as exc:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)) from exc

    await clip_service.set_reverse_variant(
        db, media_id=clip.media_id, key=result["key"], size=len(content)
    )
    await db.commit()
    logger.info(
        "admin clip reverse uploaded | character=%s clip_key=%s key=%s",
        character_id, key_value, result["key"],
    )
    return {"clip_key": key_value, "key": result["key"], "url": result["url"]}


@router.delete(
    "/characters/{character_id}/clips/{clip_key}",
    response_model=ClipDeleteResponse,
    dependencies=[Depends(require_admin)],
)
async def delete_clip(
    character_id: int, clip_key: str, db: AsyncSession = Depends(get_db)
):
    """자산 삭제(S3 + character_clip·slot·trigger·media·file_store)."""
    _storage_guard()
    key_value = _parse_clip_key(clip_key)
    deleted_key = await clip_service.delete_clip(db, character_id, key_value)
    if deleted_key is None:
        await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=f"클립을 찾을 수 없습니다: {key_value}"
        )
    try:
        removed = await run_in_threadpool(
            storage.delete_asset, character_id, CLIP_CATEGORY, key_value
        )
    except storage.StorageError as exc:
        await db.rollback()
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)) from exc
    await db.commit()
    logger.info("admin clip deleted | character=%s clip_key=%s", character_id, key_value)
    return ClipDeleteResponse(deleted=True, clip_key=key_value, removed=removed)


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
_STATIC_DIR = Path(__file__).resolve().parents[2] / "static"
_ADMIN_HTML = _STATIC_DIR / "admin.html"
_ACTIONS_HTML = _STATIC_DIR / "actions.html"


@page_router.get("/admin", response_class=HTMLResponse, include_in_schema=False)
def admin_page():
    return HTMLResponse(_ADMIN_HTML.read_text(encoding="utf-8"))


@page_router.get("/admin/actions", response_class=HTMLResponse, include_in_schema=False)
def actions_page():
    return HTMLResponse(_ACTIONS_HTML.read_text(encoding="utf-8"))
