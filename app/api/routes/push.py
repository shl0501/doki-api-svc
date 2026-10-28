"""푸시 토큰 등록. 모닝콜을 특정 기기로 보내려면 이 주소가 있어야 한다."""

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_required_member_id
from app.api.schemas.push import (
    NotificationPermissionDeleteRequest, NotificationPermissionRequest,
    NotificationPermissionResponse, PushTokenRequest, PushTokenResponse,
)
from app.db.session import get_db
from app.services.member import push_token
from app.services.member import notification_permission

router = APIRouter(prefix="/api/v1", tags=["push"])


@router.post("/me/push-token", response_model=PushTokenResponse)
async def register_push_token(
    body: PushTokenRequest,
    db: AsyncSession = Depends(get_db),
    member_id: int = Depends(get_required_member_id),
) -> PushTokenResponse:
    """이 기기로 알림을 보낼 수 있게 한다.

    앱을 켤 때마다 불러도 된다 — 같은 토큰이면 행이 늘지 않고 주인과
    마지막 확인 시각만 갱신된다.
    """
    await push_token.register(
        db, member_id=member_id, token=body.token, device_type=body.device_type
    )
    return PushTokenResponse(registered=True)


@router.delete("/me/push-token", response_model=PushTokenResponse)
async def unregister_push_token(
    body: PushTokenRequest,
    db: AsyncSession = Depends(get_db),
    member_id: int = Depends(get_required_member_id),
) -> PushTokenResponse:
    """로그아웃. 이 기기로 더 보내지 않는다."""
    removed = await push_token.unregister(db, member_id=member_id, token=body.token)
    return PushTokenResponse(registered=not removed)


@router.post("/me/notification-permission", response_model=NotificationPermissionResponse)
async def report_notification_permission(
    body: NotificationPermissionRequest,
    db: AsyncSession = Depends(get_db),
    member_id: int = Depends(get_required_member_id),
) -> NotificationPermissionResponse:
    """Store the OS setting for this installation, including guest members."""
    await notification_permission.record(
        db, member_id=member_id, installation_id=str(body.installation_id),
        platform=body.platform, permission_status=body.permission_status,
    )
    return NotificationPermissionResponse(recorded=True)


@router.delete("/me/notification-permission", response_model=NotificationPermissionResponse)
async def remove_notification_permission(
    body: NotificationPermissionDeleteRequest,
    db: AsyncSession = Depends(get_db),
    member_id: int = Depends(get_required_member_id),
) -> NotificationPermissionResponse:
    """Unlink this installation when its current member signs out."""
    await notification_permission.remove(
        db, member_id=member_id, installation_id=str(body.installation_id),
    )
    return NotificationPermissionResponse(recorded=False)
