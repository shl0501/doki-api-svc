"""웹(`X-Client-Platform: web`)에서만 쓰는 무료·유료 규칙과 회원별 하루 상한.

앱(iOS·Android·헤더 없음)은 여기를 전혀 타지 않는다 — 판정은 언제나 `client_is_web()` 가
먼저다. 해외 무료 스위치(`pricing.overseas_free`)는 앱에만 남는다(`services.pricing`).

## 웹에서 돈을 받는 것과 받지 않는 것

- 돈을 받는다: 유료 숏츠와 "너에게만" 글(숏츠 상품 구매), 분류가 `private` 인 특별행동.
  국내·해외 똑같다.
- 돈을 받지 않는다: 채팅 사진 해금, `private` 가 아닌 유료 특별행동.

무료라도 **해금·소장 행은 남긴다**(가격 0, 원장 없음). 해외 무료처럼 "읽는 쪽에서 열어 주기"로
하지 않는 이유: 하루 상한을 세려면 오늘 연 것이 행으로 있어야 하고, 한 번 연 것은 다음
접속에도 열려 있어야 한다.

## 하루 상한

값은 `app_config`(마이그레이션 124)에 있어 배포 없이 바꾼다. 날짜 경계는 한국 자정이다 —
운영 기준 시각이 KST 이고, 해외 접속자도 같은 경계를 쓴다(회원마다 시간대를 받지 않는다).

- 무료 사진 해금 `web.daily_free_photo_unlocks`
- 무료 특별행동 `web.daily_free_special_clips`
- 통화 중 AI 답장 `web.daily_call_replies` — 오프닝(턴 0)은 세지도 막지도 않는다.

상한 검사와 쓰기 사이에 잠금을 따로 잡지 않는다. 해금은 지갑 행 잠금(`_locked_user_credit`)이
이미 회원 단위로 줄을 세우므로 정확하고, 통화 답장은 동시에 들어온 몇 건이 넘칠 수 있다 —
한 사람이 같은 순간에 여러 통화를 하지 않으니 받아들인다.
"""

from __future__ import annotations

import logging
from datetime import datetime, time, timezone
from zoneinfo import ZoneInfo

from fastapi import HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.chatting.chat_stream_turn import (
    ChatStreamTurn,
    StreamOperationKind,
    StreamTurnStatus,
)
from app.models.chatting.video_chatting import VideoChatting, VideoChattingStatus
from app.models.credit.special_clip_entitlement import MemberSpecialClipEntitlement
from app.models.member.member_photo_unlock import MemberPhotoUnlock
from app.services import app_settings
from app.services.character.action_category import PRIVATE_ACTION_CATEGORY
from app.services.client_platform import client_is_web

logger = logging.getLogger(__name__)

KST = ZoneInfo("Asia/Seoul")

KIND_PHOTO = "photo"
KIND_SPECIAL_CLIP = "special_clip"

DAILY_FREE_UNLOCK_LIMIT_REACHED = "DAILY_FREE_UNLOCK_LIMIT_REACHED"
DAILY_REPLY_LIMIT_REACHED = "DAILY_REPLY_LIMIT_REACHED"
TEXT_CHAT_DISABLED = "TEXT_CHAT_DISABLED"


def photo_unlock_is_free() -> bool:
    """유료 채팅 사진을 크레딧 없이 푸는가. 웹이면 언제나다."""
    return client_is_web()


def special_clip_is_free(category: str) -> bool:
    """유료 특별행동을 크레딧 없이 여는가. 웹이고 `private` 가 아니면이다.

    `category` 는 `resolve_action_category` 를 거친 값이어야 한다 — 별칭(`mature`)이
    그대로 들어오면 `private` 를 무료로 열게 된다.
    """
    return client_is_web() and category != PRIVATE_ACTION_CATEGORY


def kst_day_start(now: datetime | None = None) -> datetime:
    """`now` 가 속한 한국 날짜의 자정을 UTC 로. 하루 상한은 이 시각부터 센다."""
    moment = now or datetime.now(timezone.utc)
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    local_midnight = datetime.combine(moment.astimezone(KST).date(), time.min, tzinfo=KST)
    return local_midnight.astimezone(timezone.utc)


class WebDailyLimitError(Exception):
    """웹 하루 상한 때문에 거절한다. 라우트는 `http_error()` 를 그대로 올린다."""

    def http_error(self) -> HTTPException:  # pragma: no cover — 하위 클래스가 정한다
        raise NotImplementedError


class DailyLimitReached(WebDailyLimitError):
    def __init__(self, code: str, *, limit: int, used: int, kind: str | None = None) -> None:
        super().__init__(f"{code}: {used}/{limit}")
        self.code = code
        self.kind = kind
        self.limit = limit
        self.used = used

    def http_error(self) -> HTTPException:
        detail: dict[str, object] = {"code": self.code}
        if self.kind is not None:
            detail["kind"] = self.kind
        detail["limit"] = self.limit
        detail["used"] = self.used
        return HTTPException(status_code=status.HTTP_429_TOO_MANY_REQUESTS, detail=detail)


class DailyLimitUnavailable(WebDailyLimitError):
    """상한 행이 없거나 값이 틀리다. 코드가 상한을 지어내지 않는다 — 무제한도 0 도 아니다."""

    def __init__(self, key: str) -> None:
        super().__init__(key)
        self.key = key

    def http_error(self) -> HTTPException:
        return HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={"code": "DAILY_LIMIT_UNAVAILABLE"},
        )


async def _limit(db: AsyncSession, setting: app_settings.AppSetting[int]) -> int:
    try:
        return await app_settings.get(db, setting)
    except app_settings.AppSettingError as exc:
        logger.error("web daily limit is unavailable: %s", setting.key)
        raise DailyLimitUnavailable(setting.key) from exc


async def free_photo_unlocks_today(
    db: AsyncSession, *, member_id: int, now: datetime | None = None
) -> int:
    """오늘(KST) 크레딧 없이 푼 사진 수. 돈을 내고 푼 것(앱·옛 웹)은 세지 않는다."""
    return int(
        await db.scalar(
            select(func.count())
            .select_from(MemberPhotoUnlock)
            .where(
                MemberPhotoUnlock.member_id == member_id,
                MemberPhotoUnlock.spent_credit == 0,
                MemberPhotoUnlock.unlocked_at >= kst_day_start(now),
            )
        )
        or 0
    )


async def free_special_clips_today(
    db: AsyncSession, *, member_id: int, now: datetime | None = None
) -> int:
    """오늘(KST) 크레딧 없이 연 특별행동 수."""
    return int(
        await db.scalar(
            select(func.count())
            .select_from(MemberSpecialClipEntitlement)
            .where(
                MemberSpecialClipEntitlement.member_id == member_id,
                MemberSpecialClipEntitlement.credit_price == 0,
                MemberSpecialClipEntitlement.granted_at >= kst_day_start(now),
            )
        )
        or 0
    )


async def ensure_free_unlock_left(
    db: AsyncSession, *, member_id: int, kind: str, now: datetime | None = None
) -> None:
    """오늘 무료 해금이 남았는가. 다 썼으면 `DailyLimitReached` 다."""
    if kind == KIND_PHOTO:
        limit = await _limit(db, app_settings.WEB_DAILY_FREE_PHOTO_UNLOCKS)
        used = await free_photo_unlocks_today(db, member_id=member_id, now=now)
    else:
        limit = await _limit(db, app_settings.WEB_DAILY_FREE_SPECIAL_CLIPS)
        used = await free_special_clips_today(db, member_id=member_id, now=now)
    if used >= limit:
        raise DailyLimitReached(
            DAILY_FREE_UNLOCK_LIMIT_REACHED, kind=kind, limit=limit, used=used
        )


async def call_replies_today(
    db: AsyncSession,
    *,
    member_id: int,
    exclude_client_message_id: str | None = None,
    now: datetime | None = None,
) -> int:
    """오늘(KST) 통화 중에 받은 AI 답장 수.

    통화에 묶인 메시지 턴(`video_chatting_id` 있음)만 센다. 오프닝은 종류가 달라 빠지고,
    실패한 턴은 답장을 못 받았으니 빠진다. 같은 `client_message_id` 의 재시도는 이미 센
    턴이라 빼고 센다 — 마지막 한 건의 재시도가 상한에 걸려 막히면 안 된다.
    """
    stmt = (
        select(func.count())
        .select_from(ChatStreamTurn)
        .where(
            ChatStreamTurn.member_id == member_id,
            ChatStreamTurn.created_at >= kst_day_start(now),
            ChatStreamTurn.operation_kind == StreamOperationKind.MESSAGE.value,
            ChatStreamTurn.status != StreamTurnStatus.FAILED.value,
            ChatStreamTurn.video_chatting_id.is_not(None),
        )
    )
    if exclude_client_message_id is not None:
        stmt = stmt.where(ChatStreamTurn.client_message_id != exclude_client_message_id)
    return int(await db.scalar(stmt) or 0)


async def active_call_id(
    db: AsyncSession, *, member_id: int, character_id: int
) -> int | None:
    """지금 걸려 있는 통화. 잠그지 않는다 — 판정용이고, 정본 판정은 원장 입장이 다시 한다."""
    return await db.scalar(
        select(VideoChatting.id)
        .where(
            VideoChatting.member_id == member_id,
            VideoChatting.character_id == character_id,
            VideoChatting.status == VideoChattingStatus.ACTIVE,
        )
        .limit(1)
    )


def text_chat_disabled() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_403_FORBIDDEN, detail={"code": TEXT_CHAT_DISABLED}
    )


async def guard_web_call_turn(
    db: AsyncSession,
    *,
    member_id: int,
    call_id: int | None,
    client_message_id: str | None = None,
) -> None:
    """웹의 메시지 한 턴을 들일지. 앱이면 아무것도 하지 않는다.

    - 통화 밖 글 채팅은 막는다(여자친구여도). 웹은 통화만 판다.
    - 통화 중이면 오늘 답장 수를 본다.
    """
    if not client_is_web():
        return
    if call_id is None:
        raise text_chat_disabled()
    limit = await _limit(db, app_settings.WEB_DAILY_CALL_REPLIES)
    used = await call_replies_today(
        db, member_id=member_id, exclude_client_message_id=client_message_id
    )
    if used >= limit:
        raise DailyLimitReached(DAILY_REPLY_LIMIT_REACHED, limit=limit, used=used)
