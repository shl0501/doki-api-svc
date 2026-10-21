"""운영 API — voice-svc 에 발행된 목소리를 사람이 알아보는 말과 함께 보여 준다.

캐릭터에 목소리를 붙일 때(`character_voice_language.voice_id`) 운영자가 UUID 대신 이름·묘사를 보고
고르게 한다. 값의 정본은 voice-svc 다 — 여기는 저장하지 않고 그대로 옮긴다.

- `name` 은 voice-svc 의 고유한 운영용 이름(`ko-F-1`), `display_name`·`description` 은 우리 서비스가
  부르는 이름·묘사다(바뀔 수 있다).
- `provider_title`·`provider_description` 은 현재 버전 baseline 의 Fish 모델 이름·묘사다.

인증은 `X-Admin-Token`(admin_payments 와 같다). voice-svc 주소·토큰이 없거나 못 읽으면 503.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel

from app.api.routes.admin_payments import require_admin_token
from app.config import get_settings
from app.services.conversation_voice.voice_assets import VoiceDeliveryClient, VoiceUnavailable

router = APIRouter(
    prefix="/api/v1/admin/voices",
    tags=["admin"],
    dependencies=[Depends(require_admin_token)],
)


class VoiceAdminItem(BaseModel):
    id: str
    name: str
    display_name: str | None
    description: str | None
    language: str | None
    version: int | None
    provider_title: str | None
    provider_description: str | None


class VoiceAdminList(BaseModel):
    voices: list[VoiceAdminItem]


def _voice_client(request: Request) -> VoiceDeliveryClient:
    """lifespan 이 배선한 클라이언트. 없으면(lifespan 없는 테스트) 설정만 보는 일회용."""
    client = getattr(request.app.state, "voice_delivery_client", None)
    if client is None:
        client = VoiceDeliveryClient(None, get_settings())
    return client


def _text(value: object) -> str | None:
    return value if isinstance(value, str) else None


def _item(voice: dict[str, object]) -> VoiceAdminItem:
    current = voice.get("current_version")
    current = current if isinstance(current, dict) else {}
    baseline = current.get("baseline")
    baseline = baseline if isinstance(baseline, dict) else {}
    version = current.get("version")
    return VoiceAdminItem(
        id=str(voice.get("id")),
        name=str(voice.get("name")),
        display_name=_text(voice.get("display_name")),
        description=_text(voice.get("description")),
        language=_text(voice.get("language")),
        version=version if isinstance(version, int) and not isinstance(version, bool) else None,
        provider_title=_text(baseline.get("provider_title")),
        provider_description=_text(baseline.get("provider_description")),
    )


@router.get("", response_model=VoiceAdminList)
async def list_voices(request: Request) -> VoiceAdminList:
    client = _voice_client(request)
    if not client.configured:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={"code": "VOICE_SERVICE_NOT_CONFIGURED"},
        )
    try:
        voices = await client.list_voices()
    except VoiceUnavailable as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={"code": "VOICE_SERVICE_UNAVAILABLE", "retryable": True},
        ) from exc
    return VoiceAdminList(voices=[_item(voice) for voice in voices if voice.get("id")])
