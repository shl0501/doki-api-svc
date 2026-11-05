"""오류 응답의 `X-Error-Code` 헤더.

오류 응답 본문에는 이미 `detail.code` 가 있다. 그런데 요청 기록 미들웨어는 본문을
읽지 않는다(스트림 응답도 지나가고, 본문을 다시 파싱하는 건 요청 경로의 비용이다).
그래서 응답을 만드는 쪽이 같은 코드를 헤더로 한 번 더 싣고, 미들웨어는
`http.response.start` 의 헤더만 본다.

코드는 `[A-Z][A-Z0-9_]{1,63}` 만 싣는다. chat-svc `http.error_mapped` 의 `errorCode`
검증과 같은 규칙이다 — 자유 문자열이 헤더나 로그로 새지 않는다.
"""

from __future__ import annotations

import re

from fastapi.encoders import jsonable_encoder
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.requests import Request
from starlette.responses import JSONResponse, Response

from app.config import get_settings
from app.errors import DomainError

ERROR_CODE_HEADER = "X-Error-Code"
_CODE = re.compile(r"[A-Z][A-Z0-9_]{1,63}\Z")


def is_error_code(value: object) -> bool:
    return isinstance(value, str) and _CODE.fullmatch(value) is not None


def error_code_headers(code: object) -> dict[str, str]:
    """켜져 있고 코드가 규칙에 맞으면 `{X-Error-Code: code}`, 아니면 빈 사전."""
    if not get_settings().error_code_header_enabled or not is_error_code(code):
        return {}
    return {ERROR_CODE_HEADER: code}  # type: ignore[dict-item]


def detail_code(detail: object) -> str | None:
    """`HTTPException.detail` 이 `{"code": ...}` 사전이면 그 코드."""
    if isinstance(detail, dict):
        code = detail.get("code")
        if is_error_code(code):
            return code
    return None


#: 업무 예외가 아닌 HTTP 오류(없는 경로·허용 안 된 메서드 등)에 싣는 코드.
_STATUS_CODES = {
    400: "BAD_REQUEST",
    401: "UNAUTHORIZED",
    403: "FORBIDDEN",
    404: "NOT_FOUND",
    405: "METHOD_NOT_ALLOWED",
    409: "CONFLICT",
    413: "PAYLOAD_TOO_LARGE",
    415: "UNSUPPORTED_MEDIA_TYPE",
    429: "TOO_MANY_REQUESTS",
}


def _error_response(
    status_code: int,
    body: dict,
    *,
    code: str | None,
    headers: dict[str, str] | None = None,
) -> Response:
    """오류 응답 한 벌. 401 이면 `WWW-Authenticate` 를, 코드가 규칙에 맞으면 `X-Error-Code` 를 붙인다."""
    out_headers = dict(headers or {})
    if status_code == 401:
        out_headers.setdefault("WWW-Authenticate", "Bearer")
    out_headers.update(error_code_headers(code))
    if status_code in (204, 304):
        return Response(status_code=status_code, headers=out_headers)
    return JSONResponse(jsonable_encoder(body), status_code=status_code, headers=out_headers)


async def domain_error_handler(request: Request, exc: Exception) -> Response:
    """업무 예외(`DomainError`)를 HTTP 응답으로 바꾸는 한 곳(ADR-0035 X10)."""
    assert isinstance(exc, DomainError)
    return _error_response(exc.status_code, exc.body(), code=exc.code, headers=exc.headers)


async def coded_http_exception_handler(
    request: Request, exc: StarletteHTTPException
) -> Response:
    """업무 예외가 아닌 HTTP 오류(프레임워크가 내는 404·405 등). 본문에 `code`·`message` 를
    더하고 옛 `detail` 은 그대로 둔다."""
    explicit = detail_code(exc.detail)
    code = explicit or _STATUS_CODES.get(exc.status_code, "HTTP_ERROR")
    message = exc.detail if isinstance(exc.detail, str) else code
    if isinstance(exc.detail, dict) and isinstance(exc.detail.get("message"), str):
        message = exc.detail["message"]
    body = {"code": code, "message": message, "detail": exc.detail}
    # `X-Error-Code` 는 업무가 정한 코드만 싣는다(상태에서 지은 코드는 본문에만).
    return _error_response(
        exc.status_code,
        body,
        code=explicit,
        headers=dict(getattr(exc, "headers", None) or {}),
    )


def install_error_handlers(app) -> None:
    """앱 진입점(`main`·`web_main`)이 부른다. 오류 → HTTP 응답은 이 두 처리기뿐이다."""
    app.add_exception_handler(DomainError, domain_error_handler)
    app.add_exception_handler(StarletteHTTPException, coded_http_exception_handler)
