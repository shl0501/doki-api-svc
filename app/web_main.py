"""웹 로그인·본인인증·결제 전용 FastAPI 프로세스.

`app.main`과 DB/JWT/라우트 구현은 공유하되 대화 스트림, AI 클라이언트,
정산 워커는 시작하지 않는다. 운영에서는 8001에 따로 띄워 Nginx의
`/web-api/`로만 연결한다.
"""

from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from starlette.middleware.trustedhost import TrustedHostMiddleware

from app.clients import open_clients
from app.config import get_settings
from app.db.session import AsyncSessionLocal, engine
from app.logging_config import configure_logging
from app.middleware.request_logging import RequestLoggingMiddleware
from app.middleware.security_headers import SecurityHeadersMiddleware
from app.services.observability.error_code import install_error_handlers
from app.web_router import web_api_router
from app.services.payment.worker import PaymentWorker


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = get_settings()
    configure_logging(settings.debug)
    # 외부 클라이언트는 진입점이 만들어 넘긴다(ADR-0035 X3). 이 프로세스는 대화 스트림을 받지 않는다.
    async with open_clients(settings, chat_stream=False) as clients:
        app.state.clients = clients
        payment_worker = None
        try:
            if settings.commerce_ready and settings.payment_worker_enabled:
                payment_worker = PaymentWorker(
                    AsyncSessionLocal,
                    clients.portone,
                    settings,
                    clients.payment_email,
                    paypal=clients.paypal,
                )
                payment_worker.start()
            app.state.payment_worker = payment_worker
            yield
        finally:
            try:
                if payment_worker is not None:
                    await payment_worker.stop()
            finally:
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
    install_error_handlers(app)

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
