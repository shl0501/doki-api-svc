"""업무 예외의 뿌리 `DomainError`.

서비스·라우트는 실패를 `DomainError` 하위 예외로 던지기만 한다. HTTP 응답으로 바꾸는
곳은 전역 처리기 한 곳(`app.api.errors.domain_error_handler`)이다(ADR-0035 X10).

하위 클래스는 두 값을 정한다.

    status_code  응답 상태 코드
    code         앱이 읽는 오류 코드(`[A-Z][A-Z0-9_]{1,63}`)

응답 본문은 다음 꼴이다.

    {"code": ..., "message": ..., <extra 칸들>, "detail": <옛 detail>}

`detail` 은 옛 앱이 읽던 값을 그대로 둔 것이다. 앱이 맨 위 `code` 로 옮긴 뒤 축소
단계에서 지운다. 옛 `detail` 꼴은 클래스의 `detail_form` 으로 정한다.

    "text"    detail = message 문자열(옛 `detail="..."`)
    "object"  detail = {"code": code, ("message": message,) **extra}

이 모듈은 웹을 모른다 — fastapi·starlette 를 import 하지 않는다.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, ClassVar, Literal

_UNSET: Any = object()


class DomainError(Exception):
    #: 클래스가 정한다. 한 클래스가 여러 코드를 싣는 옛 예외(`code` 를 인자로 받는 것)는
    #: 인스턴스가 덮어쓴다.
    status_code: int = 400
    code: str = "BAD_REQUEST"
    #: 옛 `detail` 꼴. 새 클래스는 "object" 를 쓴다.
    detail_form: Literal["text", "object"] = "object"
    #: message 를 주지 않았을 때 응답 `message` 에 싣는 문장.
    default_message: str = ""
    #: 같은 요청을 다시 하면 결과가 달라질 수 있는가. 정하지 않으면 5xx 만 그렇다.
    #: 외부 콜백이 「처리 못 한 알림」으로 남길지(아니오) 재전송을 받을지(예)를 가른다.
    retryable: bool | None = None

    def __init__(
        self,
        message: str | None = None,
        *,
        extra: Mapping[str, Any] | None = None,
        headers: Mapping[str, str] | None = None,
        detail: Any = _UNSET,
    ) -> None:
        self._message_given = message is not None
        self.message = message if message is not None else (self.default_message or self.code)
        super().__init__(self.message)
        self.extra = dict(extra or {})
        self.headers = dict(headers or {})
        #: 옛 detail 이 위 두 꼴 어디에도 맞지 않는 자리만 쓴다(그대로 싣는다).
        self._detail = detail

    @property
    def is_retryable(self) -> bool:
        return self.status_code >= 500 if self.retryable is None else self.retryable

    @property
    def detail(self) -> Any:
        """옛 앱이 읽던 `detail` 값."""
        if self._detail is not _UNSET:
            return self._detail
        if self.detail_form == "text":
            return self.message
        body: dict[str, Any] = {"code": self.code}
        if self._message_given:
            body["message"] = self.message
        body.update(self.extra)
        return body

    def body(self) -> dict[str, Any]:
        """응답 본문."""
        out: dict[str, Any] = {"code": self.code, "message": self.message}
        for key, value in self.extra.items():
            if key not in ("code", "message", "detail"):
                out[key] = value
        out["detail"] = self.detail
        return out



class ReasonedError(DomainError):
    """응답 문장과 로그 문장을 나눈 업무 예외.

    전송 실패·결제사 거절처럼 생성 인자에 로그용 이유(내부 경로·상대 응답 원문)를 싣는 예외다.
    그 이유는 응답에 나가면 안 된다. 생성 인자는 `args`(`str(exc)`·로그)에만 남고, 응답에는
    클래스가 정한 `code`·`default_message`(또는 `message=`)와 고정 칸만 싣는다.
    """

    #: 응답(옛 detail)에 늘 싣는 칸. 옛 detail 의 `code` 밖 칸이다.
    fixed_extra: ClassVar[Mapping[str, Any]] = {}
    #: 응답에 늘 싣는 헤더(Retry-After 등).
    fixed_headers: ClassVar[Mapping[str, str]] = {}

    def __init__(
        self,
        *args: object,
        message: str | None = None,
        extra: Mapping[str, Any] | None = None,
        headers: Mapping[str, str] | None = None,
        detail: Any = _UNSET,
    ) -> None:
        super().__init__(
            message,
            extra={**self.fixed_extra, **(extra or {})},
            headers={**self.fixed_headers, **(headers or {})},
            detail=detail,
        )
        self.args = args

    @property
    def reason(self) -> str:
        """로그용 이유(생성 인자)."""
        return str(self)

    def __str__(self) -> str:
        if not self.args:
            return self.message
        if len(self.args) == 1:
            return str(self.args[0])
        return str(self.args)

# ── 상태별 일반 뿌리 ─────────────────────────────────────────────
# 업무마다 뜻이 있는 코드를 쓰려면 아래를 상속해 `code` 만 바꾼다
# (예: `class CharacterNotFound(NotFound): code = "CHARACTER_NOT_FOUND"`).
# 옛 응답이 `detail="문장"` 이었던 자리를 옮기므로 `detail_form` 은 "text" 다.


class BadRequest(DomainError):
    status_code = 400
    code = "BAD_REQUEST"
    detail_form = "text"


class Unauthorized(DomainError):
    """401. 전역 처리기가 `WWW-Authenticate: Bearer` 를 붙인다."""

    status_code = 401
    code = "UNAUTHORIZED"
    detail_form = "text"


class Forbidden(DomainError):
    status_code = 403
    code = "FORBIDDEN"
    detail_form = "text"


class NotFound(DomainError):
    status_code = 404
    code = "NOT_FOUND"
    detail_form = "text"


class Conflict(DomainError):
    status_code = 409
    code = "CONFLICT"
    detail_form = "text"


class Unprocessable(DomainError):
    status_code = 422
    code = "UNPROCESSABLE"
    detail_form = "text"


class TooManyRequests(DomainError):
    status_code = 429
    code = "TOO_MANY_REQUESTS"
    detail_form = "text"


class InternalFailure(DomainError):
    """우리 쪽 상태가 틀려 처리하지 못했다(설정 행 모양 오류 등)."""

    status_code = 500
    code = "INTERNAL_ERROR"
    detail_form = "text"


class UpstreamFailure(DomainError):
    """외부 시스템 호출이 실패했다. 다시 하면 될 수 있다."""

    status_code = 502
    code = "UPSTREAM_FAILED"
    detail_form = "text"


class Unavailable(DomainError):
    """설정이 없거나 꺼져 있거나 용량이 찼다. 다시 하면 될 수 있다."""

    status_code = 503
    code = "SERVICE_UNAVAILABLE"
    detail_form = "text"
