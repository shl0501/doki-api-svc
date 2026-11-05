"""외부 콜백의 실패를 「처리 못 한 알림」 행 + 2xx 와 5xx 로 가른다(ADR-0035 X10).

결제사·스토어는 2xx 가 아니면 같은 알림을 다시 보낸다. 그래서 실패를 둘로 나눈다.

- 다시 받아도 결과가 같은 실패 — `DomainError` 중 `is_retryable` 이 아닌 것(4xx: 모르는 주문·
  등록 안 된 상품·계정 불일치 등). 4xx 를 돌려보내면 재전송만 끝없이 쌓이므로 `unprocessed_callback` 행으로
  남기고 2xx 로 받는다. 사람이 행을 보고 고친다.
- 다시 받으면 결과가 달라질 수 있는 실패 — `is_retryable` 인 `DomainError`(5xx: 설정 없음·외부
  조회 실패, 그리고 결제 보류 409)와 그 밖의 예외(DB 오류 등). 그대로 올려 2xx 가 아닌 응답으로
  돌려보내고 재전송을 받는다.

인증(서명·토큰)에 실패한 알림은 여기까지 오지 않는다 — 콜백 라우트가 먼저 거절한다.
"""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from typing import TypeVar

from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.errors import DomainError
from app.models.credit.unprocessed_callback import UnprocessedCallback

logger = logging.getLogger(__name__)

SOURCE_PORTONE = "portone"
SOURCE_APPLE = "apple"
SOURCE_GOOGLE_RTDN = "google_rtdn"

#: 「처리 못 한 알림」으로 남기고 2xx 로 받았다는 결과 표시.
UNPROCESSED = "unprocessed"

T = TypeVar("T")


def is_permanent(exc: BaseException) -> bool:
    """다시 받아도 결과가 같은 실패인가. `is_retryable` 이 아닌 `DomainError` 만 그렇다."""
    return isinstance(exc, DomainError) and not exc.is_retryable


async def record_unprocessed(
    db: AsyncSession,
    *,
    source: str,
    external_id: str,
    event_type: str | None,
    error: DomainError,
    payload: str | None,
) -> None:
    """행 하나를 남기고 확정한다. 같은 알림·같은 실패가 이미 있으면 그대로 둔다."""
    row = UnprocessedCallback(
        source=source,
        external_id=(external_id or "unknown")[:255],
        event_type=(event_type or None) and event_type[:100],
        error_code=error.code[:64],
        reason=str(error),
        payload=payload[:65535] if payload else None,
    )
    try:
        async with db.begin_nested():
            db.add(row)
            await db.flush()
    except IntegrityError:
        logger.info(
            "unprocessed callback already recorded source=%s id=%s code=%s",
            source,
            external_id,
            error.code,
        )
    await db.commit()


async def run_callback(
    db: AsyncSession,
    work: Callable[[], Awaitable[T]],
    *,
    source: str,
    external_id: str,
    event_type: str | None,
    payload: str | None,
) -> T | str:
    """`work` 를 돌린다. 영구 실패는 행으로 남기고 `UNPROCESSED` 를, 그 밖의 실패는 그대로 올린다."""
    try:
        return await work()
    except DomainError as exc:
        if not is_permanent(exc):
            raise
        await db.rollback()
        logger.warning(
            "callback not processed source=%s id=%s type=%s code=%s: %s",
            source,
            external_id,
            event_type,
            exc.code,
            exc.message,
        )
        await record_unprocessed(
            db,
            source=source,
            external_id=external_id,
            event_type=event_type,
            error=exc,
            payload=payload,
        )
        return UNPROCESSED
