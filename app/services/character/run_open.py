"""대화 run 을 열지 못한 이유(SPEC-C/LLD-C).

`chat_svc` 의 run 열기 함수(`ensure_run`, `ensure_run_for_stream`, `ensure_run_for_call`)는
예전에 이유를 버리고 `None` 을 돌려줬다. 그러면 턴 한도에 닿은 것 같은 정상 진행 상태도
라우트에서 전부 502 `CHAT_STREAM_UNAVAILABLE`(재시도 가능)이 되어 클라이언트가 같은 메시지를
여러 번 다시 보낸다. 이제 이유를 담은 `RunOpenRejected` 를 던지고, HTTP 로 어떻게 바꿀지는
라우트가 `CHAT_STREAM_TYPED_FAILURES_ENABLED` 에 따라 정한다.

분류할 수 없는 실패는 `UPSTREAM_UNAVAILABLE` 이다 — 실제 장애가 4xx 로 숨지 않게 한다.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from app.config import get_settings


class RunOpenReason(StrEnum):
    #: 열린 run 이 턴을 다 썼다. 정산을 예약했거나 이미 끝났다.
    CHAPTER_ENDED = "CHAPTER_ENDED"
    #: 이전 run 의 정산이 정해진 시간 안에 끝나지 않았다.
    SETTLEMENT_PENDING = "SETTLEMENT_PENDING"
    #: 우리 카탈로그에 이 회원이 열 챕터가 없다.
    NO_OPENABLE_CHAPTER = "NO_OPENABLE_CHAPTER"
    #: chat-svc 가 이 챕터의 세션을 404·500 으로 거절했다(콘텐츠 문제).
    CHAPTER_UNAVAILABLE = "CHAPTER_UNAVAILABLE"
    #: 그 밖의 전송 실패·예상 밖 응답·설정 누락.
    UPSTREAM_UNAVAILABLE = "UPSTREAM_UNAVAILABLE"


class NoChapterCause(StrEnum):
    ALL_COMPLETED = "ALL_COMPLETED"
    CONTENT_NOT_READY = "CONTENT_NOT_READY"


# frozen=True 로 두지 않는다. 예외가 `asynccontextmanager`(DB 세션 등)를 지나갈 때 contextlib 이
# `exc.__traceback__` 을 다시 대입하는데, frozen dataclass 는 그 대입을 FrozenInstanceError 로
# 바꿔 원래 예외를 삼킨다. eq=False 는 예외를 객체 동일성으로 비교·해시하게 둔다.
@dataclass(eq=False)
class RunOpenRejected(Exception):
    reason: RunOpenReason
    run_id: str | None = None
    chapter_uid: str | None = None
    upstream_status: int | None = None
    cause: NoChapterCause | None = None

    def __str__(self) -> str:
        return (
            f"reason={self.reason} run={self.run_id} chapter={self.chapter_uid} "
            f"upstream_status={self.upstream_status} cause={self.cause}"
        )


def typed_failures_enabled() -> bool:
    return get_settings().chat_stream_typed_failures_enabled


def settlement_wait_timeout() -> float:
    """새 run 을 열기 전에 이전 run 정산을 기다리는 상한(초).

    플래그가 꺼져 있으면 예전처럼 턴 상한(`CHAT_SVC_TURN_TIMEOUT_SECONDS`)만큼 기다린다.
    """
    settings = get_settings()
    if settings.chat_stream_typed_failures_enabled:
        return settings.settlement_wait_seconds
    return settings.chat_svc_turn_timeout_seconds
