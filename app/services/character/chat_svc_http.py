"""chat-svc REST 전송 — URL·헤더·타임아웃·예외 처리를 한 곳으로 모은다.

`chat_svc.py` 가 여덟 군데에서 각자 하던 일(클라이언트 생성, base URL 조립, 헤더
조립, 예외 삼키기)을 이 축소판이 대신한다. SSE 쪽 `ChatSvcUpstream`
(`app/services/chat_stream/upstream.py`)과 같은 규약을 따른다 — 경로 조각은
`quote(..., safe='')` 로 이스케이프하고, 클라이언트는 주입받아 소유하지 않는다.

`services/chat_stream` 에 두지 않는 이유: 의존은 지금 chat_stream → character
한 방향뿐이고, 여기서 역방향을 만들면 두 도메인이 서로를 물게 된다.

전송 실패는 **None 으로 돌려준다**(SSE 쪽처럼 예외를 던지지 않는다). chat_svc 의
공개 함수들은 "정산 조회 실패가 화면을 깨면 안 된다"는 계약으로 None 을 돌려주는데,
전송 계층이 예외를 던지면 그 계약을 지키는 try/except 가 다시 여덟 군데로 흩어진다.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Mapping
from urllib.parse import quote, urlencode

import httpx

from app.config import Settings
from app.services.character.chat_svc_batch import (
    CanonicalGenerationResult,
    ChatSvcBatchError,
    ChatSvcBatchTooLarge,
    ChatSvcBatchUnavailable,
    GenerationReference,
    MAX_BATCH_RESPONSE_BYTES,
    decode_batch_response,
    encode_batch_request,
)
from app.services.common.capacity import (
    CapacityExceeded,
    capacity_scope,
    get_budgets,
)
from app.services.observability.request_context import (
    REQUEST_ID_HEADER,
    outbound_request_id,
)

logger = logging.getLogger(__name__)


class ChatSvcRest:
    """chat-svc REST 호출 하나를 보내는 데 필요한 조립을 전부 맡는다.

    `client` 가 None 이면 요청마다 일회용 클라이언트를 열고 닫는다 — lifespan 이
    돌지 않는 컨텍스트(테스트 등)를 위한 폴백이고, 예전의 매 호출 생성과 같은
    수준이다. 운영에서는 lifespan 이 공유 클라이언트를 주입한다.
    """

    def __init__(self, client: httpx.AsyncClient | None, settings: Settings):
        self._client = client
        self._settings = settings

    @property
    def configured(self) -> bool:
        """base URL 이 설정돼 있는가. 아니면 모든 요청이 조용히 None 이다."""
        return bool((self._settings.chat_svc_base_url or "").strip())

    # ── 경로 조립 ──────────────────────────────────────────────
    # run_id·slug 는 우리가 만들지 않은 값이다. SSE 쪽(`_run_url`)과 같은 규약으로
    # 이스케이프해야 한 쪽만 인코딩되는 비대칭이 안 생긴다.

    @staticmethod
    def character_path(character_uid: str) -> str:
        return f"/v1/characters/{quote(character_uid, safe='')}"

    @staticmethod
    def journey_path(slug: str) -> str:
        return f"/v1/me/characters/{quote(slug, safe='')}/journey"

    @staticmethod
    def run_path(run_id: str, suffix: str = "") -> str:
        path = f"/v1/runs/{quote(run_id, safe='')}"
        return f"{path}/{suffix}" if suffix else path

    @staticmethod
    def generation_path(run_id: str, client_message_id: str) -> str:
        return (
            f"{ChatSvcRest.run_path(run_id, 'generation')}?"
            f"{urlencode({'clientMessageId': client_message_id})}"
        )

    @staticmethod
    def session_path(slug: str, chapter_id: str) -> str:
        return (
            f"/v1/me/characters/{quote(slug, safe='')}"
            f"/chapters/{quote(chapter_id, safe='')}/session"
        )

    @staticmethod
    def generation_batch_path() -> str:
        return "/v1/generation-results:batchGet"

    @staticmethod
    def reply_suggestions_path(run_id: str, based_on_turn_no: int | None = None) -> str:
        """추천 답변 경로. turnNo 를 주면 조회용 query 가 붙는다(생략은 POST body 용).

        runId 는 우리가 만들지 않은 값이라 다른 경로들과 같은 규약으로 이스케이프한다.
        """
        path = ChatSvcRest.run_path(run_id, "reply-suggestions")
        if based_on_turn_no is None:
            return path
        return f"{path}?{urlencode({'basedOnTurnNo': based_on_turn_no})}"

    # ── 요청 실행 ──────────────────────────────────────────────

    async def get(
        self, path: str, *, member_id: int, timeout: float | None = None
    ) -> httpx.Response | None:
        return await self._request("GET", path, member_id=member_id, timeout=timeout)

    async def post(
        self,
        path: str,
        *,
        member_id: int,
        json: dict,
        timeout: float | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> httpx.Response | None:
        return await self._request(
            "POST",
            path,
            member_id=member_id,
            json=json,
            timeout=timeout,
            extra_headers=extra_headers,
        )

    async def batch_generation_results(
        self,
        references: tuple[GenerationReference, ...],
        *,
        member_id: int,
        timeout: float,
    ) -> tuple[CanonicalGenerationResult, ...]:
        request_body = encode_batch_request(references)
        base = (self._settings.chat_svc_base_url or "").strip()
        if not base:
            raise ChatSvcBatchUnavailable("chat service is not configured")
        url = f"{base.rstrip('/')}{self.generation_batch_path()}"
        headers = {
            "X-User-Id": str(member_id),
            "X-RQC-Internal-Token": self._settings.chat_svc_internal_token,
            "Content-Type": "application/json",
        }
        if (request_id := self._outbound_request_id()) is not None:
            headers[REQUEST_ID_HEADER] = request_id

        async def read(client: httpx.AsyncClient) -> tuple[CanonicalGenerationResult, ...]:
            async with client.stream(
                "POST", url, headers=headers, content=request_body, timeout=timeout
            ) as response:
                if response.status_code != 200:
                    raise ChatSvcBatchUnavailable(
                        f"chat history batch returned {response.status_code}"
                    )
                declared = response.headers.get("Content-Length")
                if declared is not None:
                    try:
                        if int(declared) > MAX_BATCH_RESPONSE_BYTES:
                            raise ChatSvcBatchTooLarge("batch response exceeds byte limit")
                    except ValueError:
                        pass
                body = bytearray()
                async for chunk in response.aiter_bytes():
                    if len(body) + len(chunk) > MAX_BATCH_RESPONSE_BYTES:
                        raise ChatSvcBatchTooLarge("batch response exceeds byte limit")
                    body.extend(chunk)
                return decode_batch_response(bytes(body), references)

        try:
            with capacity_scope("history"):
                async with get_budgets().permit():
                    async with asyncio.timeout(timeout):
                        if self._client is not None:
                            return await read(self._client)
                        async with httpx.AsyncClient(timeout=timeout) as client:
                            return await read(client)
        except ChatSvcBatchError:
            raise
        except (httpx.HTTPError, CapacityExceeded, TimeoutError) as exc:
            logger.warning(
                "chat_svc.history_batch_failed POST %s",
                self.generation_batch_path(),
                exc_info=True,
            )
            raise ChatSvcBatchUnavailable("chat history batch unavailable") from exc

    def _outbound_request_id(self) -> str | None:
        return outbound_request_id(
            job_fallback=self._settings.chat_svc_job_request_id_enabled
        )

    async def _request(
        self,
        method: str,
        path: str,
        *,
        member_id: int,
        json: dict | None = None,
        timeout: float | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> httpx.Response | None:
        base = (self._settings.chat_svc_base_url or "").strip()
        if not base:
            # 미설정은 "위임하지 않는다"는 뜻이다. 예전 `base_or_empty()` 는 이때
            # 상대 URL 로 요청해 예외가 났고, 그 예외가 삼켜져 의미가 뒤틀렸다.
            return None
        url = f"{base.rstrip('/')}{path}"
        headers = {
            # chat-svc 는 브라우저 토큰을 받지 않는다. Platform(=우리)이 신원을 보증한다.
            "X-User-Id": str(member_id),
            "X-RQC-Internal-Token": self._settings.chat_svc_internal_token,
        }
        # 발단 요청의 상관관계 ID. 요청 밖(기동 복구, 배경 정산의 새 컨텍스트)에서는
        # job-<uuid>(켜져 있을 때) 또는 헤더 생략 → chat-svc 가 자기 ID 를 만든다.
        if (request_id := self._outbound_request_id()) is not None:
            headers[REQUEST_ID_HEADER] = request_id
        if json is not None:
            headers["Content-Type"] = "application/json"
        if extra_headers:
            headers.update(extra_headers)
        # 기본은 조회용 3초. 대사 생성·정산처럼 오래 걸리는 호출만 자리에서 늘린다.
        request_timeout = (
            timeout if timeout is not None else self._settings.chat_svc_timeout_seconds
        )
        async def request(client):
            if method == "GET" and "/generation?" in path:
                # Compatibility recovery remains finite even when the feed is
                # unavailable. Only this one generation body is buffered.
                async with client.stream(method, url, headers=headers, timeout=request_timeout) as response:
                    if response.status_code != 200:
                        return httpx.Response(response.status_code, request=response.request)
                    body = bytearray()
                    async for chunk in response.aiter_bytes():
                        if len(body) + len(chunk) > MAX_BATCH_RESPONSE_BYTES:
                            raise httpx.ReadError("generation result exceeds byte limit")
                        body.extend(chunk)
                    return httpx.Response(200, content=bytes(body), request=response.request)
            return await client.request(method, url, headers=headers, json=json, timeout=request_timeout)

        try:
            async with get_budgets().permit(lookup="/generation?" in path):
                async with asyncio.timeout(request_timeout):
                    if self._client is not None:
                        return await request(self._client)
                    async with httpx.AsyncClient(timeout=request_timeout) as client:
                        return await request(client)
        except (httpx.HTTPError, CapacityExceeded, TimeoutError):
            logger.warning("chat_svc.transport_failed %s %s", method, path, exc_info=True)
            return None
