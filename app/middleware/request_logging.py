import logging
import time

from starlette.datastructures import MutableHeaders
from starlette.requests import Request

from app.config import get_settings
from app.services.observability import events
from app.services.observability.error_code import ERROR_CODE_HEADER, is_error_code
from app.services.observability.request_context import (
    REQUEST_ID_HEADER,
    bind_request_id,
    resolve_request_id,
    unbind_request_id,
)

logger = logging.getLogger("dokilabs.request")


def _route_template(request: Request) -> str:
    # 라우팅이 끝난 뒤에만 scope 에 route 가 있다. raw path 는 쓰지 않는다 —
    # member id·slug 같은 실값이 로그에 박히고, Insights 집계 축으로도 못 쓴다.
    route = request.scope.get("route")
    return getattr(route, "path", None) or "<unmatched>"


class RequestLoggingMiddleware:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        request = Request(scope, receive=receive)
        started = time.perf_counter()
        request_id = resolve_request_id(request.headers)
        request.state.request_id = request_id
        token = bind_request_id(request_id)
        response_started = False

        async def send_response(message):
            nonlocal response_started
            if message["type"] == "http.response.start":
                response_started = True
                elapsed_ms = (time.perf_counter() - started) * 1000
                template = _route_template(request)
                status_code = message["status"]
                headers = MutableHeaders(scope=message)
                # 응답을 만든 쪽이 실은 오류 코드(`X-Error-Code`). 본문은 읽지 않는다.
                error_code = headers.get(ERROR_CODE_HEADER)
                if not is_error_code(error_code):
                    error_code = None
                if status_code >= 400 or elapsed_ms > 1000:
                    detail = {"method": request.method, "path": template,
                              "status": status_code, "ms": round(elapsed_ms, 1),
                              "request_id": request_id}
                    if error_code is not None:
                        detail["code"] = error_code
                    events.record("api.request", detail=detail)
                extra: dict[str, object] = {"request_id": request_id}
                if get_settings().structured_request_log_enabled:
                    extra.update(
                        http_method=request.method, route=template,
                        status_code=status_code, duration_ms=round(elapsed_ms, 1),
                        error_code=error_code,
                    )
                if error_code is not None:
                    logger.info(
                        "← %s %s status=%s code=%s %.1fms", request.method, template,
                        status_code, error_code, elapsed_ms, extra=extra,
                    )
                else:
                    logger.info(
                        "← %s %s status=%s %.1fms", request.method, template,
                        status_code, elapsed_ms, extra=extra,
                    )
                if REQUEST_ID_HEADER not in headers:
                    headers[REQUEST_ID_HEADER] = request_id
            # Keep the actual transport send in the response's deadline scope.
            await send(message)

        try:
            await self.app(scope, receive, send_response)
        except Exception:
            if not response_started:
                logger.exception(
                    "✗ %s %s failed after %.1fms", request.method,
                    _route_template(request), (time.perf_counter() - started) * 1000,
                    extra={"request_id": request_id},
                )
            raise
        finally:
            unbind_request_id(token)
