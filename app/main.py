import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request, status
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from starlette.middleware.trustedhost import TrustedHostMiddleware

from app.api.router import api_router
from app.api.routes.conversation_stream import stream_message, stream_opening
from app.clients import open_clients
from app.config import get_settings
from app.db.session import engine, AsyncSessionLocal
from app.services.conversation.finalization_worker import FinalizationWorker
from app.logging_config import configure_logging
from app.middleware.request_logging import RequestLoggingMiddleware
from app.services.observability import ai_log, events
from app.services.observability.error_code import install_error_handlers
from app.services.observability.gauges import GaugeEmitter
from app.middleware.security_headers import SecurityHeadersMiddleware
from app.services.client_platform import ClientPlatformMiddleware
from app.services.viewer_region import ViewerRegionMiddleware
from app.services.chat_stream.capacity import StreamCapacity
from app.services.chat_stream.relay_observer import RelayLimits
from app.services.common.capacity import CapacityBudgets, install_budgets
from app.services.common import admission_phases
from app.services.common import command_stages
from app.services.common import db_work_budget
from app.services.common.fleet_startup import validate_startup_fleet
from app.services.member.retention import RetentionPurgeWorker
from app.services.payment.worker import PaymentWorker
from app.services.payment.iap.subscription_reconcile import SubscriptionReconcileWorker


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
    role = getattr(settings, "api_process_role", "combined")
    app.state.fleet_budget = validate_startup_fleet(settings)
    configure_logging(settings.debug)
    # 기록 워커. 요청 경로는 큐에 던지기만 하고, 쓰는 일은 이쪽이 한다.
    # 기본은 꺼져 있다 — 켜려면 EVENT_LOG_ENABLED=true.
    if settings.event_log_enabled:
        events.start()
    # AI 판단을 메모리 링 버퍼에 담는다. 읽는 쪽(개발용 페이지)이 DEBUG 에서만 열리므로
    # 담는 쪽도 그때만 켠다 — 운영 프로세스가 대사를 메모리에 쌓아 둘 이유가 없다.
    if settings.debug:
        ai_log.install()
    # 접수 단계 계측. 요청 경로는 유한한 링 버퍼에만 쓰고, 파일 쓰기는 종료 시 한 번이다.
    admission_phases.install(engine)
    # 명령 단계 계측. 같은 규칙을 따르며 pool checkout/checkin 을 직접 관측한다.
    command_stages.install(engine)
    # 목적지가 지정돼 있으면 링 버퍼를 주기적으로 비운다. 종료 때 한 번만 쓰면
    # 링보다 오래 사는 실행은 앞부분을 잃고도 파일은 멀쩡해 보인다. 쓰기는 별도
    # thread 에서 하고 요청 경로는 링에만 닿는다.
    command_stages.start_collection()
    # 같은 pool 안에서 배경 작업의 동시 점유만 제한한다. 요청 경로는 물리 pool과
    # 기존 요청 소유권이 관리하므로 별도 permit을 두지 않는다. 총 연결 수는 그대로다.
    db_work_budget.install(
        db_work_budget.DbWorkBudget(background=db_work_budget.background_limit(settings))
    )

    # 외부 클라이언트는 여기서 한 번 만들어 라우트(`get_clients`)와 워커에 넘긴다(ADR-0035 X3).
    # 대화 스트림을 받지 않는 역할(control)은 SSE 풀을 열지 않는다.
    clients_scope = open_clients(settings, chat_stream=role != "control")
    clients = await clients_scope.__aenter__()
    app.state.clients = clients
    worker = None
    payment_worker: PaymentWorker | None = None
    subscription_worker = None
    purge_worker = None
    gauges: GaugeEmitter | None = None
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
        # 결제된 구독의 갱신·환불 누락 복구라 판매 입구 스위치를 보지 않는다.
        if role != "http":
            subscription_worker = SubscriptionReconcileWorker(
                AsyncSessionLocal, clients.google_play
            )
            subscription_worker.start()
        app.state.subscription_worker = subscription_worker
        # 거래 기록 파기는 하루 한 번이면 된다. 요청만 받는 프로세스에서는 돌리지 않는다.
        purge_worker = RetentionPurgeWorker(AsyncSessionLocal) if role != "http" else None
        if purge_worker is not None:
            purge_worker.start()

        app.state.capacity_budgets = CapacityBudgets.from_settings(settings)
        install_budgets(app.state.capacity_budgets)
        worker = FinalizationWorker(
            AsyncSessionLocal, clients.chat, poll_seconds=settings.call_finalization_poll_seconds,
            control_enabled=role != "http", observers_enabled=role != "control",
        )
        app.state.call_finalization_worker = worker
        worker.start()
        if role != "control":
            capacity = StreamCapacity(
                settings.chat_stream_max_concurrent_streams,
                preparing_limit=settings.chat_stream_max_preparing_requests,
                stream_limit=settings.chat_stream_max_active_streams,
                relay_limits=(RelayLimits(
                    max_frames=settings.chat_stream_relay_max_frames,
                    max_bytes=settings.chat_stream_relay_max_bytes,
                    max_age_seconds=settings.chat_stream_relay_max_age_seconds,
                    send_timeout_seconds=settings.chat_stream_relay_send_timeout_seconds,
                ) if settings.chat_stream_bounded_relay_enabled else None),
                relay_process_max_bytes=settings.chat_stream_relay_process_max_bytes,
            )
            app.state.chat_stream_capacity = capacity

        if settings.observability_gauges_enabled:
            gauges = GaugeEmitter(
                app_state=app.state,
                session_factory=AsyncSessionLocal,
                app_env=settings.app_env,
                interval_seconds=settings.observability_gauges_interval_seconds,
                stream_gauges=role != "control",
                db_gauges=role != "http",
                include_members=settings.event_log_enabled,
            )
            gauges.start()

        yield
    finally:
        try:
            if gauges is not None:
                await gauges.stop()
            if subscription_worker is not None:
                await subscription_worker.stop()
            if payment_worker is not None:
                await payment_worker.stop()
            if purge_worker is not None:
                await purge_worker.stop()
        finally:
            try:
                if worker is not None:
                    await worker.stop()
            finally:
                try:
                    # 클라이언트를 쓰는 워커가 모두 멈춘 뒤에 닫는다.
                    try:
                        await clients_scope.__aexit__(None, None, None)
                    finally:
                        install_budgets(None)
                finally:
                    try:
                        await events.stop()
                    finally:
                        try:
                            admission_phases.drain_on_shutdown()
                        finally:
                            try:
                                # 수집기를 먼저 멈춰 마지막 배출의 기록자가
                                # 하나만 남게 한다.
                                # 멈춤이 취소로 끝나도 최종 표지는 남긴다.
                                await command_stages.stop_and_drain()
                            finally:
                                db_work_budget.install(None)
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
    # 성인 콘텐츠의 "웹 전용" 축 — X-Client-Platform 헤더를 요청 문맥에 싣는다.
    app.add_middleware(ClientPlatformMiddleware)
    # 해외 성인 자기 신고 축 — CloudFront 접속 국가·주 헤더를 요청 문맥에 싣는다.
    app.add_middleware(ViewerRegionMiddleware)
    app.add_exception_handler(
        RequestValidationError,
        _request_validation_error_response,
    )
    # 업무 예외(DomainError)와 HTTP 오류를 응답으로 바꾸는 곳은 이 처리기들뿐이다(ADR-0035 X10).
    install_error_handlers(app)

    if settings.allowed_host_list:
        app.add_middleware(TrustedHostMiddleware, allowed_hosts=settings.allowed_host_list)

    if settings.cors_origin_list:
        # 헤더 목록은 web_main 과 일부러 다르다. 프로세스마다 실제로 받는 헤더만 허용한다 —
        # Last-Event-ID 는 대화 스트림 재수신이, X-Client-Platform 은 웹 전용 콘텐츠
        # 판정(ClientPlatformMiddleware)이 읽고, 둘 다 이 프로세스에만 있다.
        app.add_middleware(
            CORSMiddleware,
            allow_origins=settings.cors_origin_list,
            allow_credentials=True,
            allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
            allow_headers=[
                "Authorization",
                "Content-Type",
                "Last-Event-ID",
                "Idempotency-Key",
                "X-Client-Platform",
            ],
            expose_headers=["X-Request-Id", "X-Chat-Turn-Id"],
        )

    from app.api.routes.internal_capacity import router as capacity_router
    app.include_router(capacity_router)
    if getattr(settings, "api_process_role", "combined") == "control":
        from app.api.routes.health import router as health_router
        app.include_router(health_router)
    else:
        app.include_router(api_router)

    return app


app = create_app()
