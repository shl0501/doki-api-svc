import logging
import time

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import Response

from app.services.observability import events

logger = logging.getLogger("dokilabs.request")


class RequestLoggingMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next) -> Response:
        started = time.perf_counter()
        client = request.client.host if request.client else "unknown"
        logger.info("→ %s %s from %s", request.method, request.url.path, client)

        try:
            response = await call_next(request)
        except Exception:
            elapsed_ms = (time.perf_counter() - started) * 1000
            logger.exception(
                "✗ %s %s failed after %.1fms",
                request.method,
                request.url.path,
                elapsed_ms,
            )
            raise

        elapsed_ms = (time.perf_counter() - started) * 1000
        # 느리거나 실패한 것만 남긴다. 전부 남기면 하루 수만 줄이 쌓이는데
        # 그중 볼 값어치가 있는 건 이 둘뿐이다.
        if response.status_code >= 400 or elapsed_ms > 1000:
            events.record(
                "api.request",
                detail={
                    "method": request.method,
                    "path": request.url.path,
                    "status": response.status_code,
                    "ms": round(elapsed_ms, 1),
                },
            )
        logger.info(
            "← %s %s status=%s %.1fms",
            request.method,
            request.url.path,
            response.status_code,
            elapsed_ms,
        )
        return response
