"""웹 로그인·본인인증·결제 전용 FastAPI 프로세스.

`app.main`과 DB/JWT/라우트 구현은 공유하되 대화 스트림, AI 클라이언트,
정산 워커는 시작하지 않는다. 운영에서는 8001에 따로 띄워 Nginx의
`/web-api/`로만 연결한다.
"""

from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from starlette.middleware.trustedhost import TrustedHostMiddleware

from app.config import get_settings
from app.db.session import engine
from app.logging_config import configure_logging
from app.middleware.request_logging import RequestLoggingMiddleware
from app.middleware.security_headers import SecurityHeadersMiddleware
from app.web_router import web_api_router


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = get_settings()
    configure_logging(settings.debug)
    portone_client: httpx.AsyncClient | None = None
    if settings.portone_enabled:
        portone_client = httpx.AsyncClient(
            timeout=settings.portone_timeout_seconds,
            limits=httpx.Limits(max_connections=10, max_keepalive_connections=5),
        )
    app.state.portone_http = portone_client
    try:
        yield
    finally:
        if portone_client is not None:
            await portone_client.aclose()
        await engine.dispose()


def create_web_app() -> FastAPI:
    settings = get_settings()
    app = FastAPI(
        title=f"{settings.app_name} Web API",
        debug=settings.debug,
        lifespan=lifespan,
        docs_url="/docs" if settings.debug else None,
        redoc_url="/redoc" if settings.debug else None,
        openapi_url="/openapi.json" if settings.debug else None,
    )
    app.add_middleware(RequestLoggingMiddleware)
    app.add_middleware(SecurityHeadersMiddleware)

    if settings.allowed_host_list:
        app.add_middleware(TrustedHostMiddleware, allowed_hosts=settings.allowed_host_list)
    if settings.cors_origin_list:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=settings.cors_origin_list,
            allow_credentials=True,
            allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
            allow_headers=["Authorization", "Content-Type"],
            expose_headers=["X-Request-Id"],
        )

    app.include_router(web_api_router)
    return app


app = create_web_app()
