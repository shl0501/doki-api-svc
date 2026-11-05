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
from app.errors import Conflict, DomainError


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


#: SETTLEMENT_PENDING 의 재시도 대기(초). 클라이언트는 이만큼 기다린 뒤 한 번만 다시 묻는다.
SETTLEMENT_PENDING_RETRY_AFTER = "5"


# frozen=True 로 두지 않는다. 예외가 `asynccontextmanager`(DB 세션 등)를 지나갈 때 contextlib 이
# `exc.__traceback__` 을 다시 대입하는데, frozen dataclass 는 그 대입을 FrozenInstanceError 로
# 바꿔 원래 예외를 삼킨다. eq=False 는 예외를 객체 동일성으로 비교·해시하게 둔다.
@dataclass(eq=False)
class RunOpenRejected(DomainError):
    """run 을 열지 못했다. 공개 응답은 이유와 `CHAT_STREAM_TYPED_FAILURES_ENABLED` 로 정한다(LLD-C §5).

    플래그가 꺼져 있으면 예전과 같은 502 `{code: CHAT_STREAM_UNAVAILABLE, retryable: true}` 이고
    이유는 로그에만 남는다. 분류하지 않은 실패(`UPSTREAM_UNAVAILABLE`)는 플래그와 무관하게 502 다.

        CHAPTER_ENDED        409 {code, retryable: false, runId}
        SETTLEMENT_PENDING   409 {code, retryable: true} + Retry-After: 5
        NO_OPENABLE_CHAPTER  409 {code, retryable: false, cause}
        CHAPTER_UNAVAILABLE  503 {code, retryable: false}
    """

    reason: RunOpenReason
    run_id: str | None = None
    chapter_uid: str | None = None
    upstream_status: int | None = None
    cause: NoChapterCause | None = None

    detail_form = "object"

    def __post_init__(self) -> None:
        DomainError.__init__(self)

    # 공개 응답은 응답을 만들 때 플래그로 정한다(예외를 만든 시점이 아니다).
    @property
    def status_code(self) -> int:  # type: ignore[override]
        return self._public()[0]

    @property
    def code(self) -> str:  # type: ignore[override]
        return self._public()[1]

    @property
    def message(self) -> str:
        return self.code

    @message.setter
    def message(self, value: str) -> None:
        pass

    @property
    def extra(self) -> dict[str, object]:
        return self._public()[2]

    @extra.setter
    def extra(self, value: dict[str, object]) -> None:
        pass

    @property
    def headers(self) -> dict[str, str]:
        return dict(self._public()[3])

    @headers.setter
    def headers(self, value: dict[str, str]) -> None:
        pass

    def _public(self) -> tuple[int, str, dict[str, object], dict[str, str]]:
        unavailable = (502, "CHAT_STREAM_UNAVAILABLE", {"retryable": True}, {})
        if not typed_failures_enabled():
            return unavailable
        if self.reason is RunOpenReason.CHAPTER_ENDED:
            return 409, "CHAPTER_ENDED", {"retryable": False, "runId": self.run_id}, {}
        if self.reason is RunOpenReason.SETTLEMENT_PENDING:
            return (
                409, "SETTLEMENT_PENDING", {"retryable": True},
                {"Retry-After": SETTLEMENT_PENDING_RETRY_AFTER},
            )
        if self.reason is RunOpenReason.NO_OPENABLE_CHAPTER:
            cause = self.cause.value if self.cause is not None else None
            return 409, "NO_OPENABLE_CHAPTER", {"retryable": False, "cause": cause}, {}
        if self.reason is RunOpenReason.CHAPTER_UNAVAILABLE:
            return 503, "CHAPTER_UNAVAILABLE", {"retryable": False}, {}
        return unavailable

    def __str__(self) -> str:
        return (
            f"reason={self.reason} run={self.run_id} chapter={self.chapter_uid} "
            f"upstream_status={self.upstream_status} cause={self.cause}"
        )


class LocaleNotAvailable(Conflict):
    """chat-svc 에 그 언어의 챕터 사본이 없어 세션을 열지 못했다. 409 `{code, locale}`."""

    code = "LOCALE_NOT_AVAILABLE"
    detail_form = "object"

    def __init__(self, locale: object) -> None:
        super().__init__(extra={"locale": locale})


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
