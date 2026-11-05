"""대화·통화 도메인의 업무 예외."""

from __future__ import annotations

from collections.abc import Mapping

from app.errors import Conflict, DomainError, Forbidden, NotFound, Unavailable
from app.services.common.retry_after import RETRY_AFTER_SECONDS


class CallNotFound(NotFound):
    """이 회원의 통화가 아니거나 없다. 404 문장."""

    code = "CALL_NOT_FOUND"
    default_message = "통화를 찾을 수 없습니다."


class CallNotReady(Conflict):
    """아직 통화를 열 수 없는 캐릭터다. 409 문장."""

    code = "CALL_NOT_READY"
    default_message = "아직 통화를 준비 중인 캐릭터입니다."


class CallFinalizationInProgress(Conflict):
    """통화 마무리(정산·종료)가 진행 중이라 새 일을 받지 않는다. 409 `{code}` + `Retry-After`."""

    code = "CALL_FINALIZATION_IN_PROGRESS"
    detail_form = "object"

    def __init__(self) -> None:
        super().__init__(headers={"Retry-After": RETRY_AFTER_SECONDS})


class CallClosed(Conflict):
    """통화가 정산 없이 닫혔다(예: `RUN_GONE`). 409 `{code}` — 코드는 통화 상태가 정한다."""

    detail_form = "object"

    def __init__(self, code: str) -> None:
        self.code = code
        super().__init__()


class ChatSettlementUnavailable(Unavailable):
    """통화 결과(정산)를 아직 확인할 수 없다. 503 `{code, retryable, message}` + `Retry-After`."""

    code = "CHAT_SETTLEMENT_UNAVAILABLE"
    detail_form = "object"
    default_message = "통화 결과를 아직 확인할 수 없습니다. 잠시 후 다시 시도해 주세요."

    def __init__(self) -> None:
        # 옛 detail 의 칸 순서(code, retryable, message)를 지킨다.
        super().__init__(
            extra={"retryable": True, "message": self.default_message},
            headers={"Retry-After": RETRY_AFTER_SECONDS},
        )


class GuestCallLimitReached(Forbidden):
    """게스트 체험 통화 횟수를 다 썼다. 403 `{code, limit, used}`."""

    code = "GUEST_CALL_LIMIT_REACHED"
    detail_form = "object"

    def __init__(self, *, limit: int, used: int) -> None:
        super().__init__(extra={"limit": limit, "used": used})


class ObserverCapacityExceeded(Unavailable):
    """마무리·세션 결과를 기다릴 관찰자 자리가 없다. 503 `{code, retryable: true}` + `Retry-After`.

    작업(정산·세션 요청)은 그대로 남고 이 요청만 거절한다.
    """

    code = "CHAT_STREAM_CAPACITY_EXCEEDED"
    detail_form = "object"

    def __init__(self) -> None:
        super().__init__(
            extra={"retryable": True}, headers={"Retry-After": RETRY_AFTER_SECONDS}
        )


class ReplySuggestionsRejected(DomainError):
    """추천 답변 조회 거절. 상태·코드는 자리마다 다르다.

    detail 은 `{code, retryable}` 이고 `retryable` 은 503 일 때만 참이다.
    """

    detail_form = "object"

    def __init__(
        self, status_code: int, code: str, *, headers: Mapping[str, str] | None = None
    ) -> None:
        self.status_code = status_code
        self.code = code
        super().__init__(extra={"retryable": status_code == 503}, headers=headers)
