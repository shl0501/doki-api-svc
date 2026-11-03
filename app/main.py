import logging
from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI, Request, status
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from starlette.middleware.trustedhost import TrustedHostMiddleware
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.api.router import api_router
from app.api.routes.conversation_stream import stream_message, stream_opening
from app.config import get_settings
from app.db.session import engine, AsyncSessionLocal
from app.services.conversation.finalization_worker import FinalizationWorker
from app.logging_config import configure_logging
from app.middleware.request_logging import RequestLoggingMiddleware
from app.services.observability import ai_log, events
from app.services.observability.error_code import coded_http_exception_handler
from app.services.observability.gauges import GaugeEmitter
from app.middleware.security_headers import SecurityHeadersMiddleware
from app.services.client_platform import ClientPlatformMiddleware
from app.services.viewer_region import ViewerRegionMiddleware
from app.services.character import chat_svc
from app.services.character.chat_svc_http import ChatSvcRest
from app.services.chat_stream.capacity import StreamCapacity
from app.services.chat_stream.relay_observer import RelayLimits
from app.services.common.capacity import CapacityBudgets, install_budgets
from app.services.common import admission_phases
from app.services.common import command_stages
from app.services.common import db_work_budget
from app.services.common.fleet_startup import validate_startup_fleet
from app.services.conversation_voice.voice_assets import VoiceDeliveryClient
from app.services.payment.email import build_payment_email_sender
from app.services.payment.paypal import PayPalClient
from app.services.payment.portone.client import PortOneClient
from app.services.member.retention import RetentionPurgeWorker
from app.services.payment.worker import PaymentWorker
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

    # chat-svc REST(journey 조회·run 열기·정산·턴). SSE 풀과 분리한다 — SSE 풀은
    # `validate_security_settings` 가 스트림+복구 수만큼 커넥션을 보장하는 전용
    # 풀이고, 기본 타임아웃도 read=None 이라 REST 에 그대로 쓰면 위험하다.
    # 짧은 REST·원본 조회·정산 예약분의 합은 이 풀의 크기 이하다.
    rest_client = None
    client = None
    worker = None
    # 포트원. 호출 한 번이 길어야 30초라 chat-svc 풀과 타임아웃 성격이 전혀 다르고,
    # 결제가 느릴 때 대화용 커넥션을 잡아먹으면 안 되므로 풀을 따로 둔다.
    portone_client: httpx.AsyncClient | None = None
    payment_worker: PaymentWorker | None = None
    if settings.portone_enabled:
        portone_client = httpx.AsyncClient(
            timeout=settings.portone_timeout_seconds,
            limits=httpx.Limits(
                max_connections=settings.portone_http_max_connections,
                max_keepalive_connections=settings.portone_http_max_keepalive_connections,
            ),
        )
    app.state.portone_http = portone_client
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
    subscription_worker = None
    if settings.subscription_allowance_enabled and role != "http":
        from app.api.routes.payments_iap import get_google_play_client
        from app.services.payment.iap.subscription_reconcile import SubscriptionReconcileWorker
        subscription_worker = SubscriptionReconcileWorker(AsyncSessionLocal, get_google_play_client)
        subscription_worker.start()
    app.state.subscription_worker = subscription_worker
    # 거래 기록 파기는 하루 한 번이면 된다. 요청만 받는 프로세스에서는 돌리지 않는다.
    purge_worker = RetentionPurgeWorker(AsyncSessionLocal) if role != "http" else None
    if purge_worker is not None:
        purge_worker.start()
    gauges: GaugeEmitter | None = None
    try:
        app.state.capacity_budgets = CapacityBudgets.from_settings(settings)
        install_budgets(app.state.capacity_budgets)
        # 내부 서비스(chat·voice)는 Cloud Map 주소다 — 롤링 교체 중 DNS 가 가리키는 태스크가 아직 듣지
        # 않거나 막 사라졌을 수 있다(TTL 10s). 인프라 ADR v1/003 "호출자가 재시도한다"를 여기 한 곳에서
        # 지킨다: 연결 수립 실패만 재시도하고(요청이 전송된 뒤의 실패는 재시도하지 않아 멱등성과 무관),
        # 두 공용 풀이 같은 transport 설정을 쓴다.
        def internal_transport() -> httpx.AsyncHTTPTransport:
            return httpx.AsyncHTTPTransport(retries=settings.internal_http_connect_retries)

        rest_client = httpx.AsyncClient(
            transport=internal_transport(),
            timeout=settings.chat_svc_timeout_seconds,
            limits=httpx.Limits(max_connections=settings.chat_rest_http_max_connections, max_keepalive_connections=settings.chat_rest_http_max_keepalive_connections),
        )
        chat_svc.set_transport(ChatSvcRest(rest_client, settings))
        # 커밋된 턴의 저장된 음성 재생은 같은 REST 풀(chat-svc 와 공유)로 voice-svc 를 부른다. 캐시하지
        # 않는다 — 자산 본문은 바이트라 프로세스에 들고 있을 물건이 아니다. (저작 오프닝의 CDN 주소 해석은
        # 2026-09-17 폐지 — 첫 마디도 회선으로 나간다.)
        voice_delivery = VoiceDeliveryClient(rest_client, settings)
        app.state.voice_delivery_client = voice_delivery
        if not voice_delivery.configured:
            logger.info(
                "voice replay disabled — VOICE_SERVICE_URL/TOKEN unset; "
                "turn voice endpoints answer 503"
            )
        worker = FinalizationWorker(
            AsyncSessionLocal, poll_seconds=settings.call_finalization_poll_seconds,
            control_enabled=role != "http", observers_enabled=role != "control",
        )
        app.state.call_finalization_worker = worker
        worker.start()
        if role != "control":
            client = httpx.AsyncClient(
                transport=internal_transport(),
                limits=httpx.Limits(
                    max_connections=settings.chat_stream_http_max_connections,
                    max_keepalive_connections=settings.chat_stream_http_max_keepalive_connections,
                ),
                timeout=httpx.Timeout(
                    settings.chat_svc_turn_timeout_seconds,
                    read=settings.chat_stream_idle_read_timeout_seconds,
                ),
            )
            upstream = ChatSvcUpstream(client, settings)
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
            app.state.chat_stream_upstream = upstream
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
                    if client is not None:
                        await client.aclose()
                finally:
                    try:
                        chat_svc.set_transport(None)
                        install_budgets(None)
                        if rest_client is not None:
                            await rest_client.aclose()
                    finally:
                        try:
                            await events.stop()
                        finally:
                            try:
                                if portone_client is not None:
                                    await portone_client.aclose()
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
    # 오류 코드를 `X-Error-Code` 헤더로도 싣는다(꺼져 있으면 기본 처리기와 같다).
    app.add_exception_handler(StarletteHTTPException, coded_http_exception_handler)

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
