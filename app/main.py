import logging
from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI, Request, status
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from starlette.middleware.trustedhost import TrustedHostMiddleware

from app.api.router import api_router
from app.api.routes.conversation_stream import stream_message, stream_opening
from app.config import get_settings
from app.db.session import engine
from app.logging_config import configure_logging
from app.middleware.request_logging import RequestLoggingMiddleware
from app.services.observability import ai_log, events
from app.middleware.security_headers import SecurityHeadersMiddleware
from app.services.character import chat_svc
from app.services.character.chat_svc_http import ChatSvcRest
from app.services.chat_stream.capacity import StreamCapacity
from app.services.chat_stream.opening_audio import OpeningAudioResolver
from app.services.chat_stream.upstream import ChatSvcUpstream


logger = logging.getLogger(__name__)


async def _request_validation_error_response(
    request: Request, exc: RequestValidationError
) -> JSONResponse:
    route = request.scope.get("route")
    if getattr(route, "endpoint", None) not in {stream_message, stream_opening}:
        return await request_validation_exception_handler(request, exc)

    detail = [
        {
            "type": error["type"],
            "loc": list(error["loc"]),
        }
        for error in exc.errors()
    ]
    return JSONResponse(
        status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
        content={"detail": detail},
    )


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = get_settings()
    configure_logging(settings.debug)
    # 기록 워커. 요청 경로는 큐에 던지기만 하고, 쓰는 일은 이쪽이 한다.
    # 기본은 꺼져 있다 — 켜려면 EVENT_LOG_ENABLED=true.
    if settings.event_log_enabled:
        events.start()
    # AI 판단을 메모리 링 버퍼에 담는다. 개발용 페이지가 이걸 읽는다.
    ai_log.install()

    # chat-svc REST(journey 조회·run 열기·정산·턴). SSE 풀과 분리한다 — SSE 풀은
    # `validate_security_settings` 가 스트림+복구 수만큼 커넥션을 보장하는 전용
    # 풀이고, 기본 타임아웃도 read=None 이라 REST 에 그대로 쓰면 위험하다.
    # limits 는 턴당 수 건 + 배경 정산 수준이라 설정으로 빼지 않고 여기 박는다.
    rest_client = httpx.AsyncClient(
        timeout=settings.chat_svc_timeout_seconds,
        limits=httpx.Limits(max_connections=20, max_keepalive_connections=10),
    )
    chat_svc.set_transport(ChatSvcRest(rest_client, settings))
    # 저작 오프닝 음성 해석(voice-svc `GET /openings/:id`). REST 풀을 같이 쓴다 — 통화 시작마다
    # 최대 한 건이고 성공은 캐시된다. 미설정이면 UUID 오프닝이 자막만 나가므로 기동 때 한 번 남긴다.
    opening_audio = OpeningAudioResolver(rest_client, settings)
    app.state.opening_audio_resolver = opening_audio
    if not opening_audio.configured:
        logger.info(
            "opening audio resolver disabled — VOICE_SERVICE_URL/TOKEN unset; "
            "UUID openings stream with audioUrl null"
        )

    # chat-svc SSE 중계. 클라이언트 하나당 커넥션을 새로 열면 풀이 터지므로
    # 프로세스 수명 동안 httpx 클라이언트 하나를 공유한다. read=None 이라
    # 스트림이 열려 있는 동안은 읽기 타임아웃이 걸리지 않는다.
    # 중계는 순수 pass-through 다. 끊긴 턴의 결과는 chat-svc 가 내부 API 로 밀어 주므로
    # 여기서 되살릴 것이 없다.
    client: httpx.AsyncClient | None = None
    try:
        client = httpx.AsyncClient(
            limits=httpx.Limits(
                max_connections=settings.chat_stream_http_max_connections,
                max_keepalive_connections=settings.chat_stream_http_max_keepalive_connections,
            ),
            timeout=httpx.Timeout(settings.chat_svc_turn_timeout_seconds, read=None),
        )
        upstream = ChatSvcUpstream(client, settings)
        capacity = StreamCapacity(settings.chat_stream_max_concurrent_streams)
        app.state.chat_stream_upstream = upstream
        app.state.chat_stream_capacity = capacity

        yield
    finally:
        try:
            if client is not None:
                await client.aclose()
        finally:
            try:
                # 뽑기를 닫기보다 먼저 — 종료 중에 시작되는 배경 정산은 닫힌 공유
                # 클라이언트 대신 일회용 폴백으로 돈다.
                chat_svc.set_transport(None)
                await rest_client.aclose()
            finally:
                await events.stop()
                await engine.dispose()


def create_app() -> FastAPI:
    settings = get_settings()

    app = FastAPI(
        title=settings.app_name,
        debug=settings.debug,
        lifespan=lifespan,
        docs_url="/docs" if settings.debug else None,
        redoc_url="/redoc" if settings.debug else None,
        openapi_url="/openapi.json" if settings.debug else None,
    )

    app.add_middleware(RequestLoggingMiddleware)
    app.add_middleware(SecurityHeadersMiddleware)
    app.add_exception_handler(
        RequestValidationError,
        _request_validation_error_response,
    )

    if settings.allowed_host_list:
        app.add_middleware(TrustedHostMiddleware, allowed_hosts=settings.allowed_host_list)

    if settings.cors_origin_list:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=settings.cors_origin_list,
            allow_credentials=True,
            allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
            allow_headers=["Authorization", "Content-Type", "Last-Event-ID"],
            expose_headers=["X-Request-Id", "X-Chat-Turn-Id"],
        )

    app.include_router(api_router)

    return app


app = create_app()
