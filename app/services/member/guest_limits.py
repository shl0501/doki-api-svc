"""게스트가 가입 없이 쓸 수 있는 양.

체험은 열어 두되 끝이 있어야 한다. 무제한이면 가입할 이유가 없고, 너무 짧으면
무엇을 가입하는지 모른 채 벽을 만난다.

**세는 일은 서버가 한다.** 앱에서만 막으면 재설치로 초기화되고, 몇 명이 벽에 닿았는지도
알 수 없다. 앱은 서버가 돌려준 사유 코드를 보고 가입 화면을 띄우기만 한다.
"""

from __future__ import annotations

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.member.member import Member
from app.models.chatting.video_chatting import VideoChatting
from app.services import app_settings


async def call_limit(db: AsyncSession) -> int:
    """게스트가 걸 수 있는 통화 수(`guest.call_limit`).

    쇼츠 한도(`guest.shorts_limit`)는 서버가 세지 않는다 — 목록은 다 주고, 펼쳐서 본
    편을 앱이 센다. 두 값 모두 `GET /api/v1/app/config` 로 앱에 내려간다.
    """
    return await app_settings.get(db, app_settings.GUEST_CALL_LIMIT)


async def is_guest(db: AsyncSession, member_id: int | None) -> bool:
    """로그인하지 않았거나 게스트 세션인가.

    회원이 없는 것(`None`)도 게스트로 본다 — 둘 다 "아직 가입하지 않은 사람"이고
    한도를 다르게 둘 이유가 없다.
    """
    if member_id is None:
        return True
    return (await db.scalar(select(Member.status).where(Member.id == member_id))) == "guest"


async def calls_used(db: AsyncSession, member_id: int) -> int:
    """이 사람이 지금까지 건 통화 수. 끝난 통화도 센다 — 체험은 소모된다."""
    return (
        await db.scalar(
            select(func.count())
            .select_from(VideoChatting)
            .where(VideoChatting.member_id == member_id)
        )
    ) or 0
