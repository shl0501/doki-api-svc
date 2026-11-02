"""웹 로그인·본인인증·결제 전용 FastAPI 프로세스.

`app.main`과 DB/JWT/라우트 구현은 공유하되 대화 스트림, AI 클라이언트,
정산 워커는 시작하지 않는다. 운영에서는 8001에 따로 띄워 Nginx의
`/web-api/`로만 연결한다.
"""

from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.middleware.trustedhost import TrustedHostMiddleware

from app.config import get_settings
from app.db.session import AsyncSessionLocal, engine
from app.logging_config import configure_logging
from app.middleware.request_logging import RequestLoggingMiddleware
from app.middleware.security_headers import SecurityHeadersMiddleware
from app.services.observability.error_code import coded_http_exception_handler
from app.web_router import web_api_router
from app.services.payment.email import build_payment_email_sender
from app.services.payment.paypal import PayPalClient
from app.services.payment.portone.client import PortOneClient
from app.services.payment.worker import PaymentWorker


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = get_settings()
    configure_logging(settings.debug)
    portone_client: httpx.AsyncClient | None = None
    if settings.portone_enabled:
        portone_client = httpx.AsyncClient(
            timeout=settings.portone_timeout_seconds,
            limits=httpx.Limits(
                max_connections=settings.portone_http_max_connections,
                max_keepalive_connections=settings.portone_http_max_keepalive_connections,
            ),
        )
    app.state.portone_http = portone_client
    payment_worker = None
    if settings.commerce_ready and settings.payment_worker_enabled:
        payment_worker = PaymentWorker(
            AsyncSessionLocal,
            PortOneClient(settings, portone_client),
            settings,
            build_payment_email_sender(settings),
            paypal=PayPalClient(settings, portone_client),
        )
        payment_worker.start()
    app.state.payment_worker = payment_worker
    try:
        yield
    finally:
        if payment_worker is not None:
            await payment_worker.stop()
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
    app.add_exception_handler(StarletteHTTPException, coded_http_exception_handler)

    if settings.allowed_host_list:
        app.add_middleware(TrustedHostMiddleware, allowed_hosts=settings.allowed_host_list)
    if settings.cors_origin_list:
        # 헤더 목록은 main 보다 좁다. 이 프로세스에는 대화 스트림도 웹 전용 콘텐츠 판정도
        # 없어서 Last-Event-ID 와 X-Client-Platform 을 받을 이유가 없다.
        app.add_middleware(
            CORSMiddleware,
            allow_origins=settings.cors_origin_list,
            allow_credentials=True,
            allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
            allow_headers=["Authorization", "Content-Type", "Idempotency-Key"],
            expose_headers=["X-Request-Id"],
        )

    app.include_router(web_api_router)
    return app


app = create_web_app()
