"""Store the latest device setting without tying it to FCM token delivery."""

from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.member.member_notification_permission import MemberNotificationPermission


async def record(
    db: AsyncSession, *, member_id: int, installation_id: str,
    platform: str, permission_status: str,
) -> None:
    row = await db.scalar(
        select(MemberNotificationPermission)
        .where(MemberNotificationPermission.installation_id == installation_id)
        .with_for_update()
    )
    if row is None:
        db.add(MemberNotificationPermission(
            installation_id=installation_id, member_id=member_id,
            platform=platform, permission_status=permission_status,
        ))
    else:
        row.member_id = member_id
        row.platform = platform
        row.permission_status = permission_status
        row.last_reported_at = func.now()
    await db.commit()


async def remove(db: AsyncSession, *, member_id: int, installation_id: str) -> None:
    await db.execute(
        delete(MemberNotificationPermission).where(
            MemberNotificationPermission.installation_id == installation_id,
            MemberNotificationPermission.member_id == member_id,
        )
    )
    await db.commit()
