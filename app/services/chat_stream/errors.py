"""대화 스트림(`/conversations/{ref}/…:stream`·`/turns/…`)과 chat-svc 내부 콜백의 업무 예외.

스트림 거절의 옛 detail 은 `{"code": ..., ["retryable": true,] ...}` 꼴이다. 앱은 `detail.code`
를 읽는다.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from app.errors import Conflict, DomainError, NotFound, Unauthorized, Unprocessable
from app.services.common.retry_after import RETRY_AFTER_SECONDS


class ChatStreamRejected(DomainError):
    """스트림 요청 거절. 상태·코드는 자리마다 다르다(인스턴스가 정한다).

    detail 은 `{code}` 이고 `retryable` 이 참이면 `"retryable": true` 를 더한다. 재시도 불가를
    명시해야 하는 자리는 `extra` 로 `retryable: False` 를 싣는다.
    """

    detail_form = "object"

    def __init__(
        self,
        status_code: int,
        code: str,
        *,
        retryable: bool = False,
        headers: Mapping[str, str] | None = None,
        extra: Mapping[str, Any] | None = None,
    ) -> None:
        self.status_code = status_code
        self.code = code
        fields: dict[str, Any] = {"retryable": True} if retryable else {}
        fields.update(extra or {})
        super().__init__(extra=fields, headers=headers)


class AdmissionFenced(Conflict, LookupError):
    """입장한 턴이 run 을 붙이기 전에 정리됐다(만료된 미연결 입장 정리). 409 재시도 가능.

    옛 `LookupError(turn_id)` 자리다 — 그 예외를 잡던 곳을 위해 `LookupError` 로도 남는다.
    """

    code = "CHAT_STREAM_ADMISSION_IN_PROGRESS"
    detail_form = "object"

    def __init__(self, *args: object) -> None:
        super().__init__(
            extra={"retryable": True}, headers={"Retry-After": RETRY_AFTER_SECONDS}
        )
        self.args = args


class ChatStreamDisabled(NotFound):
    """`CHAT_STREAM_ENABLED` 가 꺼져 있다. 옛 응답은 본문 없는 404(`"Not Found"`)."""

    code = "CHAT_STREAM_DISABLED"
    default_message = "Not Found"


class DevChatDisabled(NotFound):
    """개발용 원본 중계(`/api/v1/dev/chat`)는 debug 에서만 열린다."""

    code = "DEV_CHAT_DISABLED"
    default_message = "Not Found"


class StreamTurnNotFound(NotFound):
    """이 회원·이 캐릭터의 턴이 아니거나 run 이 아직 안 붙었다. 404 문장."""

    code = "STREAM_TURN_NOT_FOUND"
    default_message = "턴을 찾을 수 없습니다."


# ── chat-svc → Platform 내부 콜백(`/internal/chat-stream`) ─────────────
# 상태·detail 은 chat-svc 와의 계약이다.


class InternalTokenRequired(Unauthorized):
    code = "INTERNAL_TOKEN_REQUIRED"
    default_message = "internal token required"


class InternalMemberIdInvalid(Unprocessable):
    code = "INTERNAL_MEMBER_ID_INVALID"
    default_message = "userId must be an integer member id"


class TerminalTurnUnknown(NotFound):
    code = "CHAT_STREAM_TURN_UNKNOWN"
    default_message = "unknown chat stream turn"


class TerminalDeliveryRejected(Conflict):
    """낡은 시도라 반영하지 않았다. 409 `{"outcome": "rejected"}`."""

    code = "TERMINAL_DELIVERY_REJECTED"

    def __init__(self) -> None:
        super().__init__(detail={"outcome": "rejected"})
