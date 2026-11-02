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

from fastapi.exception_handlers import http_exception_handler
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.requests import Request
from starlette.responses import Response

from app.config import get_settings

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


async def coded_http_exception_handler(
    request: Request, exc: StarletteHTTPException
) -> Response:
    """FastAPI 기본 처리기에 `X-Error-Code` 만 더한다. 본문·상태·다른 헤더는 그대로다."""
    response = await http_exception_handler(request, exc)
    if ERROR_CODE_HEADER not in response.headers:
        response.headers.update(error_code_headers(detail_code(exc.detail)))
    return response
