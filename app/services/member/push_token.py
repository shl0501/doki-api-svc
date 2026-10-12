"""푸시 토큰 등록·해제.

토큰은 기기에 붙는다. 그래서 등록은 "회원 밑에 하나 더 만든다"가 아니라
**그 토큰 행의 주인을 지금 회원으로 맞춘다**이다. 같은 폰에 다른 계정으로
로그인하면 이전 주인에게 가던 알림이 그 순간 멈춰야 맞다.
"""

from __future__ import annotations

from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import MemberDevice


async def register(
    db: AsyncSession, *, member_id: int, token: str, device_type: str | None
) -> MemberDevice:
    """토큰을 이 회원 것으로 등록한다. 이미 있으면 주인과 시각만 갱신한다."""
    token = token.strip()
    row = await db.scalar(select(MemberDevice).where(MemberDevice.fcm_token == token))
    if row is None:
        row = MemberDevice(member_id=member_id, fcm_token=token, device_type=device_type)
        db.add(row)
    else:
        if row.member_id != member_id:
            # 이전 주인의 모닝콜 알람 표시를 새 주인에게 넘기지 않는다. 앱이 다시 알려 줄 때까지
            # 이 기기는 소리 푸시를 받는다(조용해야 할 때 울리는 쪽이 안전하다).
            row.morning_call_alarms = None
        row.member_id = member_id
        if device_type:
            row.device_type = device_type
        row.last_seen_at = func.now()
    await db.commit()
    await db.refresh(row)
    return row


async def unregister(db: AsyncSession, *, member_id: int, token: str) -> bool:
    """로그아웃 등으로 이 기기에 더 보내지 않는다.

    주인이 맞는 경우에만 지운다 — 남의 토큰을 지울 수 있으면 그것만으로
    상대의 알림을 끊을 수 있다.
    """
    res = await db.execute(
        delete(MemberDevice).where(
            MemberDevice.fcm_token == token.strip(),
            MemberDevice.member_id == member_id,
        )
    )
    await db.commit()
    return bool(res.rowcount)


async def tokens_for(db: AsyncSession, member_id: int) -> list[str]:
    """이 회원에게 푸시를 보낼 주소 전부. 발송기가 쓴다."""
    rows = await db.scalars(
        select(MemberDevice.fcm_token).where(MemberDevice.member_id == member_id)
    )
    return list(rows)


async def drop_tokens(db: AsyncSession, tokens: list[str]) -> int:
    """FCM 이 "이 주소는 없다"고 답한 토큰을 지운다.

    `unregister` 와 달리 주인을 확인하지 않는다 — 사용자의 요청이 아니라
    FCM 의 판정이고, 죽은 주소를 남겨 둘 이유가 없다.
    """
    if not tokens:
        return 0
    res = await db.execute(delete(MemberDevice).where(MemberDevice.fcm_token.in_(tokens)))
    await db.commit()
    return res.rowcount or 0
