"""voice-svc 배달 원장 조회 — 커밋된 턴 하나의 저장된 WAV 를 찾아 바이트로 읽는다.

같은 클라이언트가 발행된 Voice 목록(`GET /api/v1/voices`)도 읽는다 — 어드민이 캐릭터에 목소리를 고를 때
사람이 알아보는 이름·묘사를 보여 주기 위해서다(`list_voices`). 같은 주소·토큰·용량 예산을 쓴다.

`ChatSvcRest`(`app/services/character/chat_svc_http.py`)와 같은 규약을 따른다:
클라이언트는 주입받아 소유하지 않고, `None` 이면 일회용 클라이언트를 연다(lifespan 없는 테스트).
Bearer 는 voice-svc 제품 토큰이고 `X-Request-Id` 를 그대로 넘긴다.

**실패를 삼키지 않는다.** 재생은 소리가 곧 요청의 전부다 — 못 가져오면 `VoiceUnavailable` 로
올려 라우트가 503 을 내고 앱이 다시 시도하게 한다. (저작 첫 마디도 이제 다른 턴처럼 회선으로
나가고 같은 원장에 남으므로 turn 0 재생도 이 경로다 — 2026-09-17.)

서명 자산(ADR-0007 이 미룬 CloudFront signed URL)은 쓰지 않는다. 바이트는 인증된 이 요청이
직접 중계하므로 유출될 URL 자체가 생기지 않는다.
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from urllib.parse import quote

import httpx

from app.config import Settings
from app.errors import DomainError, Unavailable
from app.errors import ReasonedError
from app.services.common.capacity import CapacityExceeded, capacity_scope, get_budgets
from app.services.observability.request_context import (
    REQUEST_ID_HEADER,
    current_request_id,
)

logger = logging.getLogger(__name__)

#: 사용자가 실제로 들은 발화만 재생한다. `script` 는 제작·검수용 배달이다.
_UTTERANCE_KIND = "utterance"
#: 아직 끝나지 않은 배달. 잠시 뒤 다시 물으면 될 수 있다는 뜻이다.
_PENDING_STATUSES = frozenset({"accepted", "rendering"})
#: 배달 목록은 최신 우선이고 한 턴의 파트 수는 문장 모드에서도 이보다 훨씬 작다.
_DELIVERY_PAGE_LIMIT = 100


class VoiceUnavailable(ReasonedError, Unavailable):
    """voice-svc 에 물어보지 못했다 — 전송 실패·타임아웃·용량 초과·5xx·미구현.

    503 `{code: VOICE_SERVICE_UNAVAILABLE, retryable: true}`. 이유(생성 인자)는 로그에만 남는다.
    """

    code = "VOICE_SERVICE_UNAVAILABLE"
    detail_form = "object"
    fixed_extra = {"retryable": True}


class VoiceServiceNotConfigured(Unavailable):
    """voice-svc 주소·토큰이 없다(운영 목소리 목록). 503 `{code}`."""

    code = "VOICE_SERVICE_NOT_CONFIGURED"
    detail_form = "object"


class VoiceReplayRejected(DomainError):
    """커밋된 턴의 음성 재생 거절. 상태·코드는 자리마다 다르다.

    detail 은 `{code}` 이고 재시도할 수 있으면 `"retryable": true` 를 더한다.
    """

    detail_form = "object"

    def __init__(self, status_code: int, code: str, *, retryable: bool = False) -> None:
        self.status_code = status_code
        self.code = code
        super().__init__(extra={"retryable": True} if retryable else None)


@dataclass(frozen=True, slots=True)
class VoicePart:
    seq: int
    asset_id: str


@dataclass(frozen=True, slots=True)
class VoiceLookup:
    parts: tuple[VoicePart, ...]
    #: 아직 만들어지는 중인 배달이 있다. 파트가 없으면 "없다"가 아니라 "아직"이다.
    pending: bool


def _is_seq(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def _combined_is_stored(assets: object, combined_asset_id: str) -> bool:
    if not isinstance(assets, list):
        return False
    for asset in assets:
        if not isinstance(asset, dict):
            continue
        if asset.get("asset_id") != combined_asset_id:
            continue
        return asset.get("status") == "stored"
    return False


class VoiceDeliveryClient:
    def __init__(self, client: httpx.AsyncClient | None, settings: Settings):
        self._client = client
        self._settings = settings

    @property
    def configured(self) -> bool:
        """주소와 토큰이 둘 다 있어야 묻는다. 아니면 라우트가 503 으로 막는다."""
        return bool((self._settings.voice_service_url or "").strip()) and bool(
            (self._settings.voice_service_token or "").strip()
        )

    async def lookup(
        self, *, run_id: str, turn_ref: str, seq: int | None = None
    ) -> VoiceLookup:
        """이 run·턴의 발화 배달에서 재생할 자산을 고른다.

        같은 seq 에 배달이 여러 번 있을 수 있다(재시도). 목록이 최신 우선이므로 먼저 만난
        완료본을 쓴다. 완성되지 않은 배달은 파트가 아니라 `pending` 으로만 센다.
        """
        params: dict[str, str] = {
            "run_id": run_id,
            "turn_ref": turn_ref,
            "limit": str(_DELIVERY_PAGE_LIMIT),
        }
        if seq is not None:
            params["seq"] = str(seq)
        response = await self._get(self._url("/api/v1/tts/deliveries"), params=params)
        if response.status_code != 200:
            logger.warning(
                "voice_replay.deliveries_unavailable",
                extra={"status_code": response.status_code},
            )
            raise VoiceUnavailable(
                f"voice-svc deliveries responded {response.status_code}"
            )
        try:
            payload = response.json()
        except ValueError as exc:
            raise VoiceUnavailable("voice-svc deliveries returned invalid JSON") from exc
        if not isinstance(payload, dict) or not isinstance(
            payload.get("deliveries"), list
        ):
            raise VoiceUnavailable("voice-svc deliveries returned an unexpected body")

        ready: dict[int, str] = {}
        pending = False
        for entry in payload["deliveries"]:
            if not isinstance(entry, dict) or entry.get("kind") != _UTTERANCE_KIND:
                continue
            trace = entry.get("trace")
            if not isinstance(trace, dict) or not _is_seq(trace.get("seq")):
                continue
            entry_seq = int(trace["seq"])
            status_value = entry.get("status")
            if status_value in _PENDING_STATUSES:
                pending = True
                continue
            if status_value != "completed":
                continue
            combined = entry.get("combined_asset_id")
            if not isinstance(combined, str) or not combined:
                pending = True
                continue
            if not _combined_is_stored(entry.get("assets"), combined):
                pending = True
                continue
            ready.setdefault(entry_seq, combined)
        parts = tuple(
            VoicePart(seq=part_seq, asset_id=ready[part_seq]) for part_seq in sorted(ready)
        )
        return VoiceLookup(parts=parts, pending=pending)

    async def list_voices(self) -> list[dict[str, object]]:
        """발행된(active) Voice 목록 — voice-svc 응답의 `voices` 그대로. 못 읽으면 `VoiceUnavailable`."""
        response = await self._get(self._url("/api/v1/voices"), params={})
        if response.status_code != 200:
            logger.warning(
                "voice_catalog.unavailable", extra={"status_code": response.status_code}
            )
            raise VoiceUnavailable(f"voice-svc voices responded {response.status_code}")
        try:
            payload = response.json()
        except ValueError as exc:
            raise VoiceUnavailable("voice-svc voices returned invalid JSON") from exc
        voices = payload.get("voices") if isinstance(payload, dict) else None
        if not isinstance(voices, list):
            raise VoiceUnavailable("voice-svc voices returned an unexpected body")
        return [voice for voice in voices if isinstance(voice, dict)]

    async def read_asset(self, asset_id: str) -> bytes | None:
        """자산 본문. 아직 저장 전(409)이거나 없는(404) 자산은 `None` 이다."""
        url = self._url(f"/api/v1/tts/assets/{quote(asset_id, safe='')}/content")
        return await self._read(url)

    def _url(self, path: str) -> str:
        base = self._settings.voice_service_url.strip().rstrip("/")
        return f"{base}{path}"

    def _headers(self) -> dict[str, str]:
        headers = {
            "Authorization": f"Bearer {self._settings.voice_service_token.strip()}"
        }
        if (request_id := current_request_id()) is not None:
            headers[REQUEST_ID_HEADER] = request_id
        return headers

    async def _get(self, url: str, *, params: dict[str, str]) -> httpx.Response:
        timeout = self._settings.voice_asset_timeout_seconds
        headers = self._headers()
        try:
            with capacity_scope("short"):
                async with get_budgets().permit():
                    async with asyncio.timeout(timeout):
                        if self._client is not None:
                            return await self._client.get(
                                url, params=params, headers=headers, timeout=timeout
                            )
                        async with httpx.AsyncClient(timeout=timeout) as client:
                            return await client.get(
                                url, params=params, headers=headers, timeout=timeout
                            )
        except (httpx.HTTPError, CapacityExceeded, TimeoutError) as exc:
            logger.warning("voice_replay.transport_failed", exc_info=True)
            raise VoiceUnavailable("voice-svc request failed") from exc

    async def _read(self, url: str) -> bytes | None:
        timeout = self._settings.voice_asset_timeout_seconds
        headers = self._headers()
        try:
            with capacity_scope("short"):
                async with get_budgets().permit():
                    async with asyncio.timeout(timeout):
                        if self._client is not None:
                            return await self._read_bytes(
                                self._client, url, headers=headers, timeout=timeout
                            )
                        async with httpx.AsyncClient(timeout=timeout) as client:
                            return await self._read_bytes(
                                client, url, headers=headers, timeout=timeout
                            )
        except (httpx.HTTPError, CapacityExceeded, TimeoutError) as exc:
            logger.warning("voice_replay.transport_failed", exc_info=True)
            raise VoiceUnavailable("voice-svc request failed") from exc

    async def _read_bytes(
        self,
        client: httpx.AsyncClient,
        url: str,
        *,
        headers: dict[str, str],
        timeout: float,
    ) -> bytes | None:
        # 통째로 받기 전에 끊는다. 상한을 넘는 응답은 프로세스 메모리에 들이지 않는다.
        limit = self._settings.voice_asset_max_bytes
        async with client.stream(
            "GET", url, headers=headers, timeout=timeout
        ) as response:
            if response.status_code in (404, 409):
                return None
            if response.status_code != 200:
                logger.warning(
                    "voice_replay.asset_unavailable",
                    extra={"status_code": response.status_code},
                )
                raise VoiceUnavailable(
                    f"voice-svc asset responded {response.status_code}"
                )
            declared = response.headers.get("Content-Length")
            if declared is not None and declared.isdigit() and int(declared) > limit:
                raise VoiceUnavailable("voice-svc asset exceeds the byte limit")
            chunks: list[bytes] = []
            size = 0
            async for chunk in response.aiter_bytes():
                size += len(chunk)
                if size > limit:
                    raise VoiceUnavailable("voice-svc asset exceeds the byte limit")
                chunks.append(chunk)
            return b"".join(chunks)
