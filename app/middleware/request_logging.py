import logging
import time

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import Response

from app.services.observability import events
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


class RequestLoggingMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next) -> Response:
        started = time.perf_counter()
        # call_next 앞에서 묶어야 라우트 핸들러와 거기서 만든 배경 태스크까지
        # contextvar 를 상속받는다 — outbound 전파가 이 상속에 기댄다.
        request_id = resolve_request_id(request.headers)
        request.state.request_id = request_id
        token = bind_request_id(request_id)
        try:
            try:
                response = await call_next(request)
            except Exception:
                elapsed_ms = (time.perf_counter() - started) * 1000
                logger.exception(
                    "✗ %s %s failed after %.1fms",
                    request.method,
                    _route_template(request),
                    elapsed_ms,
                    extra={"request_id": request_id},
                )
                raise

            elapsed_ms = (time.perf_counter() - started) * 1000
            template = _route_template(request)
            # 느리거나 실패한 것만 남긴다. 전부 남기면 하루 수만 줄이 쌓이는데
            # 그중 볼 값어치가 있는 건 이 둘뿐이다.
            if response.status_code >= 400 or elapsed_ms > 1000:
                events.record(
                    "api.request",
                    detail={
                        "method": request.method,
                        "path": template,
                        "status": response.status_code,
                        "ms": round(elapsed_ms, 1),
                        "request_id": request_id,
                    },
                )
            logger.info(
                "← %s %s status=%s %.1fms",
                request.method,
                template,
                response.status_code,
                elapsed_ms,
                extra={"request_id": request_id},
            )
            # SSE 프록시 경로는 chat-svc 가 돌려준 X-Request-Id 를 이미 relay
            # 한다(전파가 붙은 뒤엔 같은 값). 덮지 말고 빈 자리만 채운다.
            if REQUEST_ID_HEADER not in response.headers:
                response.headers[REQUEST_ID_HEADER] = request_id
            return response
        finally:
            unbind_request_id(token)
