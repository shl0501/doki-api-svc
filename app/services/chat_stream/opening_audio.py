"""저작 오프닝(turn 0) 음성 해석 — chat-svc `audioRef`(voice-svc 오프닝 자산 UUID) → CDN 주소.

chat-svc 는 첫 마디의 음성을 voice-svc 오프닝 자산 UUID 로만 안다. 객체 키(`voice-svc/public/
openings/<uuid>.mp3`)의 정본은 voice-svc `opening_assets` 원장이고, CDN 조립은 플랫폼 몫이다.
그래서 중계는 `output_ready` 프레임을 받은 뒤 여기서 한 번 voice-svc 를 묻고 `audioUrl` 을 덧씌운다.

계약 두 가지:
- **절대 오프닝을 실패시키지 않는다.** voice-svc 장애·타임아웃·404·retired·비공개 키는 전부
  `audioUrl: null`(자막만) 이다 — 첫 마디는 소리 없이도 성립한다.
- **UUID 하나는 불변이다.** 재발행은 새 UUID 이므로 성공은 프로세스 수명 동안 캐시하고, 실패만
  짧게 음성 캐시해 장애 중 통화마다 voice-svc 를 두드리지 않는다. 같은 UUID 동시 요청은 한 번만 나간다.

`ChatSvcRest`(`app/services/character/chat_svc_http.py`)와 같은 규약 — 클라이언트는 주입받아
소유하지 않고, `None` 이면 일회용 클라이언트를 연다(lifespan 없는 테스트 폴백).

전환기: 옛 키 모양(`api-svc/characters/…/openings/…`)의 `audioRef` 는 `sse.py` 가 동기 단계에서
그대로 CDN 주소로 풀고 여기 오지 않는다. 옛 run 스냅샷이 소멸하면 그 분기를 지운다.
"""

from __future__ import annotations

import asyncio
import logging
import time
from urllib.parse import quote

import httpx

from app.config import Settings
from app.services.common.capacity import CapacityExceeded, capacity_scope, get_budgets
from app.services.chat_stream.sse import opening_asset_id_of, with_audio_url
from app.services.chat_stream.types import NormalizedStreamFrame
from app.services.observability.request_context import (
    REQUEST_ID_HEADER,
    current_request_id,
)

logger = logging.getLogger(__name__)

#: 이 접두사 밖의 키는 CDN 이 열지 않는다(infra static-cdn 버킷 정책). voice-svc 가 잘못 답해도
#: 403 주소를 앱에 내주지 않도록 여기서 한 번 더 막는다.
PUBLIC_KEY_PREFIX = "voice-svc/public/"
_POSITIVE_CACHE_LIMIT = 1024


class OpeningAudioResolver:
    def __init__(self, client: httpx.AsyncClient | None, settings: Settings):
        self._client = client
        self._settings = settings
        self._positive: dict[str, str] = {}
        self._negative_until: dict[str, float] = {}
        self._inflight: dict[str, asyncio.Future[str | None]] = {}

    @property
    def configured(self) -> bool:
        """주소와 토큰이 둘 다 있어야 묻는다. 아니면 네트워크 없이 None 이다."""
        return bool((self._settings.voice_service_url or "").strip()) and bool(
            (self._settings.voice_service_token or "").strip()
        )

    async def public_url(self, opening_id: str) -> str | None:
        if not self.configured:
            return None
        cached = self._positive.get(opening_id)
        if cached is not None:
            return cached
        until = self._negative_until.get(opening_id)
        if until is not None:
            if until > time.monotonic():
                return None
            del self._negative_until[opening_id]
        inflight = self._inflight.get(opening_id)
        if inflight is not None:
            return await asyncio.shield(inflight)
        future: asyncio.Future[str | None] = asyncio.get_running_loop().create_future()
        self._inflight[opening_id] = future
        try:
            result = await self._resolve(opening_id)
        except BaseException as exc:  # 취소 포함 — 기다리는 쪽도 같은 결과를 봐야 한다.
            if not future.done():
                future.set_exception(exc)
            raise
        else:
            if not future.done():
                future.set_result(result)
            return result
        finally:
            self._inflight.pop(opening_id, None)

    async def _resolve(self, opening_id: str) -> str | None:
        url = await self._fetch(opening_id)
        if url is None:
            self._negative_until[opening_id] = (
                time.monotonic() + self._settings.opening_audio_negative_cache_seconds
            )
            return None
        if len(self._positive) >= _POSITIVE_CACHE_LIMIT:
            self._positive.clear()
        self._positive[opening_id] = url
        return url

    async def _fetch(self, opening_id: str) -> str | None:
        base = self._settings.voice_service_url.strip().rstrip("/")
        url = f"{base}/api/v1/openings/{quote(opening_id, safe='')}"
        headers = {"Authorization": f"Bearer {self._settings.voice_service_token.strip()}"}
        if (request_id := current_request_id()) is not None:
            headers[REQUEST_ID_HEADER] = request_id
        timeout = self._settings.voice_service_timeout_seconds
        try:
            with capacity_scope("short"):
                async with get_budgets().permit():
                    async with asyncio.timeout(timeout):
                        if self._client is not None:
                            response = await self._client.get(url, headers=headers, timeout=timeout)
                        else:
                            async with httpx.AsyncClient(timeout=timeout) as client:
                                response = await client.get(url, headers=headers, timeout=timeout)
        except (httpx.HTTPError, CapacityExceeded, TimeoutError):
            logger.warning(
                "opening_audio.transport_failed",
                extra={"opening_id": opening_id},
                exc_info=True,
            )
            return None
        if response.status_code != 200:
            logger.warning(
                "opening_audio.unresolved",
                extra={"opening_id": opening_id, "status_code": response.status_code},
            )
            return None
        try:
            payload = response.json()
        except ValueError:
            logger.warning("opening_audio.invalid_body", extra={"opening_id": opening_id})
            return None
        if not isinstance(payload, dict):
            logger.warning("opening_audio.invalid_body", extra={"opening_id": opening_id})
            return None
        status_value = payload.get("status")
        object_key = payload.get("object_key")
        if status_value != "published":
            logger.warning(
                "opening_audio.not_published",
                extra={"opening_id": opening_id, "status": status_value},
            )
            return None
        if not isinstance(object_key, str) or not object_key.startswith(PUBLIC_KEY_PREFIX):
            logger.warning(
                "opening_audio.key_not_public",
                extra={"opening_id": opening_id},
            )
            return None
        from app.services.storage import public_url

        return public_url(object_key)


async def resolve_frame_audio(
    frame: NormalizedStreamFrame,
    resolver: OpeningAudioResolver | None,
    *,
    turn_id: str | None = None,
) -> NormalizedStreamFrame:
    """오프닝 `output_ready` 의 `audioRef` 가 UUID 면 voice-svc 로 풀어 `audioUrl` 을 덧씌운다.

    그 밖의 프레임(일반 턴, 옛 키 모양, `audioRef: null`)은 그대로 돌려준다.
    """
    opening_id = opening_asset_id_of(frame)
    if opening_id is None or resolver is None:
        return frame
    audio_url = await resolver.public_url(opening_id)
    if audio_url is None:
        logger.warning(
            "opening audio unresolved — subtitles only",
            extra={"turn_id": turn_id, "opening_id": opening_id},
        )
    return with_audio_url(frame, audio_url)
