"""외부 클라이언트를 만드는 유일한 곳 (ADR-0035 X3).

진입점 — 앱 lifespan(`app.main`·`app.web_main`), 워커 main(`app.morning_call_worker`),
운영 CLI(`app.ops.finalization_ops`) — 만 `open_clients` 를 부르고, 받은 묶음을 맨 위에서
부르는 함수까지 인자로 넘긴다. 서비스는 클라이언트를 만들지도, 모듈 전역에 붙들지도 않는다.
`tests/test_external_clients_contract.py` 가 이 규칙을 센다.

요청 시한은 여기서 클라이언트를 만들 때 싣는다. 같은 상대에게 시한이 다른 호출이 있으면
전송(연결 풀) 하나를 함께 쓰는 클라이언트를 시한마다 하나씩 만든다 — 풀 크기는 그대로다.
호출 자리의 `timeout=` 은 남은 예산으로 줄이는 값에만 남는다.

시한 값은 지금 값을 옮겨 왔다. 설정에서 읽는 일은 순번 17(X12) 몫이다.
"""

from __future__ import annotations

import contextlib
import logging
from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Any

import httpx

from app.config import Settings
from app.services.character.chat_svc_http import ChatSvcClients, ChatSvcRest
from app.services.chat_stream.upstream import ChatSvcUpstream
from app.services.conversation_voice.voice_assets import VoiceDeliveryClient
from app.services.payment.paypal import PayPalClient
from app.services.payment.portone.client import PortOneClient

logger = logging.getLogger(__name__)

#: 카카오 토큰 교환·사용자 조회.
KAKAO_HTTP_TIMEOUT_SECONDS = 10.0
#: 사전 등록 알림(웹훅). 실패해도 등록은 끝난다.
PREREGISTRATION_NOTIFY_TIMEOUT_SECONDS = 5.0
#: 통화 중 한마디(aside) 생성 대기. 턴 예산(45초)보다 짧게 둔다.
CHAT_ASIDE_TIMEOUT_SECONDS = 20.0
#: 기동 복구가 생성 결과를 한 번에 묻는 batchGet.
CHAT_RECOVERY_BATCH_TIMEOUT_SECONDS = 5.0
#: 구글 플레이 개발자 API.
GOOGLE_PLAY_TIMEOUT_SECONDS = 10.0

GOOGLE_JWKS_URL = "https://www.googleapis.com/oauth2/v3/certs"
APPLE_JWKS_URL = "https://appleid.apple.com/auth/keys"


@dataclass
class ExternalClients:
    """진입점이 만든 외부 클라이언트 묶음. 설정이 꺼진 것은 None 이다."""

    chat: ChatSvcClients
    #: chat-svc SSE. 대화 스트림을 받지 않는 역할(control)에서는 None.
    chat_stream: ChatSvcUpstream | None
    voice: VoiceDeliveryClient
    portone: PortOneClient
    paypal: PayPalClient
    google_play: Any | None
    apple_verifier: Any | None
    kakao_http: httpx.AsyncClient
    google_jwks: Any
    apple_jwks: Any
    fcm: Any | None
    preregistration_http: httpx.AsyncClient
    clip_pick_llm: Any | None
    payment_email: Any | None


def _internal_transport(settings: Settings, limits: httpx.Limits) -> httpx.AsyncHTTPTransport:
    # 내부 서비스(chat·voice)는 Cloud Map 주소다 — 롤링 교체 중 DNS 가 가리키는 태스크가 아직
    # 듣지 않거나 막 사라졌을 수 있다(TTL 10s). 인프라 ADR v1/003 "호출자가 재시도한다"를 여기
    # 한 곳에서 지킨다: 연결 수립 실패만 재시도한다(요청이 전송된 뒤의 실패는 재시도하지 않아
    # 멱등성과 무관). 풀 크기는 전송에 싣는다 — httpx 는 transport 를 받으면 클라이언트의
    # `limits` 를 버린다.
    return httpx.AsyncHTTPTransport(
        retries=settings.internal_http_connect_retries, limits=limits
    )


@contextlib.asynccontextmanager
async def open_clients(
    settings: Settings, *, chat_stream: bool = True
) -> AsyncIterator[ExternalClients]:
    """외부 클라이언트를 모두 만들고, 빠져나갈 때 닫는다."""
    async with contextlib.AsyncExitStack() as stack:

        async def owned(client, *, close=None):
            stack.push_async_callback(close or client.aclose)
            return client

        # ── chat-svc REST·voice-svc ─────────────────────────────
        # 짧은 REST·원본 조회·정산 예약분의 합은 이 풀의 크기 이하다(`config.py` 가 검증).
        # SSE 풀과 나눈다 — SSE 는 read 시한이 없고 스트림 수만큼 연결을 보장해야 한다.
        rest_transport = _internal_transport(
            settings,
            httpx.Limits(
                max_connections=settings.chat_rest_http_max_connections,
                max_keepalive_connections=settings.chat_rest_http_max_keepalive_connections,
            ),
        )
        stack.push_async_callback(rest_transport.aclose)

        async def rest(timeout: float | httpx.Timeout) -> httpx.AsyncClient:
            return await owned(httpx.AsyncClient(transport=rest_transport, timeout=timeout))

        chat = ChatSvcClients(
            lookup=ChatSvcRest(await rest(settings.chat_svc_timeout_seconds), settings),
            # 정산·완료 대기는 챕터 판정이라 수십 초가 걸린다 — 조회용 시한으로는 반드시 끊긴다.
            turn=ChatSvcRest(await rest(settings.chat_svc_turn_timeout_seconds), settings),
            aside=ChatSvcRest(await rest(CHAT_ASIDE_TIMEOUT_SECONDS), settings),
            recovery=ChatSvcRest(await rest(CHAT_RECOVERY_BATCH_TIMEOUT_SECONDS), settings),
        )
        # 커밋된 턴의 저장된 음성 재생도 같은 풀로 voice-svc 를 부른다.
        voice = VoiceDeliveryClient(await rest(settings.voice_asset_timeout_seconds), settings)
        if not voice.configured:
            logger.info(
                "voice replay disabled — VOICE_SERVICE_URL/TOKEN unset; "
                "turn voice endpoints answer 503"
            )

        # ── chat-svc SSE ───────────────────────────────────────
        upstream: ChatSvcUpstream | None = None
        if chat_stream:
            stream_transport = _internal_transport(
                settings,
                httpx.Limits(
                    max_connections=settings.chat_stream_http_max_connections,
                    max_keepalive_connections=settings.chat_stream_http_max_keepalive_connections,
                ),
            )
            stack.push_async_callback(stream_transport.aclose)
            upstream = ChatSvcUpstream(
                await owned(
                    httpx.AsyncClient(
                        transport=stream_transport,
                        timeout=httpx.Timeout(
                            settings.chat_svc_turn_timeout_seconds,
                            read=settings.chat_stream_idle_read_timeout_seconds,
                        ),
                    )
                ),
                settings,
            )

        # ── 결제사(포트원·페이팔) ───────────────────────────────
        # 호출 한 번이 길어야 30초라 chat-svc 풀과 시한 성격이 다르고, 결제가 느릴 때 대화용
        # 연결을 잡아먹으면 안 되므로 풀을 따로 둔다.
        payment_transport = httpx.AsyncHTTPTransport(
            limits=httpx.Limits(
                max_connections=settings.portone_http_max_connections,
                max_keepalive_connections=settings.portone_http_max_keepalive_connections,
            )
        )
        stack.push_async_callback(payment_transport.aclose)
        portone = PortOneClient(
            settings,
            await owned(
                httpx.AsyncClient(
                    transport=payment_transport, timeout=settings.portone_timeout_seconds
                )
            ),
        )
        paypal = PayPalClient(
            settings,
            await owned(
                httpx.AsyncClient(
                    transport=payment_transport, timeout=settings.paypal_timeout_seconds
                )
            ),
        )

        # ── 인앱결제 ───────────────────────────────────────────
        google_play = await _google_play(settings, owned)
        apple_verifier = _apple_verifier(settings)

        # ── 로그인 ─────────────────────────────────────────────
        kakao_http = await owned(httpx.AsyncClient(timeout=KAKAO_HTTP_TIMEOUT_SECONDS))
        from jwt import PyJWKClient

        google_jwks = PyJWKClient(GOOGLE_JWKS_URL, cache_keys=True)
        apple_jwks = PyJWKClient(APPLE_JWKS_URL, cache_keys=True)

        # ── 푸시(FCM) ──────────────────────────────────────────
        fcm = await _fcm(settings, owned)

        # ── 그 밖 ──────────────────────────────────────────────
        preregistration_http = await owned(
            httpx.AsyncClient(timeout=PREREGISTRATION_NOTIFY_TIMEOUT_SECONDS)
        )
        clip_pick_llm = await _clip_pick_llm(settings, owned)
        payment_email = _payment_email(settings)

        yield ExternalClients(
            chat=chat,
            chat_stream=upstream,
            voice=voice,
            portone=portone,
            paypal=paypal,
            google_play=google_play,
            apple_verifier=apple_verifier,
            kakao_http=kakao_http,
            google_jwks=google_jwks,
            apple_jwks=apple_jwks,
            fcm=fcm,
            preregistration_http=preregistration_http,
            clip_pick_llm=clip_pick_llm,
            payment_email=payment_email,
        )


async def _google_play(settings: Settings, owned):
    from app.services.payment.iap.google import GooglePlayClient, token_source_for
    from app.services.payment.iap.errors import IapNotConfigured

    if not settings.google_play_ready:
        return None
    try:
        source = token_source_for(settings.google_play_service_account_json)
    except IapNotConfigured as exc:
        logger.error("google play service account is invalid: %s", exc.message)
        return None
    # 결제 건수가 적다. 포트원 풀은 빌리지 않는다(결제사와 묶이지 않게).
    return GooglePlayClient(
        package_name=settings.google_play_package_name.strip(),
        token_source=source,
        http=await owned(httpx.AsyncClient(timeout=GOOGLE_PLAY_TIMEOUT_SECONDS)),
    )


def _apple_verifier(settings: Settings):
    from app.services.payment.iap.apple import AppleVerifier

    if not settings.apple_iap_ready:
        return None
    app_apple_id = settings.apple_iap_app_apple_id.strip()
    return AppleVerifier(
        bundle_id=settings.apple_iap_bundle_id.strip(),
        environment=settings.apple_iap_environment,
        app_apple_id=int(app_apple_id) if app_apple_id.isdigit() else None,
    )


async def _fcm(settings: Settings, owned):
    from app.services.member.push_send import FcmClient, load_credentials

    loaded = load_credentials(settings)
    if loaded is None:
        return None
    credentials, project_id = loaded
    return FcmClient(
        credentials=credentials,
        project_id=project_id,
        http=await owned(httpx.AsyncClient(timeout=settings.fcm_timeout_seconds)),
    )


async def _clip_pick_llm(settings: Settings, owned):
    from app.services.character_chat.llm.client import (
        AsyncOpenAICompatibleLLMClient,
        SystemOneChoiceClient,
        clip_pick_llm_config,
    )

    config = clip_pick_llm_config(settings)
    if config is None:
        return None
    if config.choice_api:
        # 턴마다 부르므로 연결을 이어 쓴다. 새 TLS 연결은 한국에서 0.25~0.3초쯤 더 든다.
        # httpx 기본은 쉬는 연결을 5초 뒤 닫는데, 통화 턴 사이는 대개 10~30초라 매번 새로
        # 맺고 있었다. 60초 쥐고 있는다 — 상대(Cloudflare)가 먼저 끊으면 httpx 가 다시 맺는다.
        http = await owned(
            httpx.AsyncClient(
                timeout=config.timeout_seconds,
                headers={"Authorization": f"Bearer {config.api_key}"},
                limits=httpx.Limits(keepalive_expiry=60.0),
            )
        )
        return SystemOneChoiceClient(
            http=http,
            model=config.model,
            base_url=config.base_url,
            error_label=config.error_label,
            capacity_settings=settings,
            provider=config.provider,
        )
    from openai import AsyncOpenAI

    sdk = AsyncOpenAI(
        api_key=config.api_key,
        base_url=config.base_url,
        timeout=config.timeout_seconds,
        # 재시도 0 — 시한이 진짜 상한이어야 "시간 안에 못 고르면 무작위"가 성립한다.
        max_retries=0,
    )
    await owned(sdk, close=sdk.close)
    return AsyncOpenAICompatibleLLMClient(
        sdk=sdk,
        model=config.model,
        error_label=config.error_label,
        reasoning_effort=config.reasoning_effort,
        capacity_settings=settings,
        provider=config.provider,
    )


def build_s3_client(settings: Settings):
    """S3 boto3 클라이언트. 버킷이 없으면 None.

    쓰는 곳은 운영 스크립트(미디어 적재·썸네일)이고, 각 스크립트의 main 이 진입점으로서 한 번
    부른다. 앱 요청 경로는 S3 를 읽고 쓰지 않는다(주소 조립뿐)이라 `open_clients` 에는 없다.
    """
    from app.services.storage.s3 import s3_client_kwargs

    if not settings.aws_s3_bucket.strip():
        return None
    import boto3

    return boto3.client("s3", **s3_client_kwargs(settings))


def _payment_email(settings: Settings):
    from app.services.payment.email import SesPaymentEmailSender, ses_client_kwargs

    if not settings.payment_email_from.strip():
        return None
    import boto3

    return SesPaymentEmailSender(settings, boto3.client("sesv2", **ses_client_kwargs(settings)))
