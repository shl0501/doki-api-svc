"""통화 음성(TTS) — 응답 텍스트를 mp3로 만들어 S3에 올리고 공개 URL을 돌려준다.

재생 길이는 서버에서 재지 않는다. mp3 길이를 알려면 프레임을 파싱하거나 의존성을 하나
더 들여야 하는데, 클라이언트는 어차피 오디오를 로드해야 재생하고 AVPlayer 가 그때
정확한 길이를 알려 준다. 그 값으로 발화 영상 왕복 구간을 맞추는 게 추정보다 정확하다.

같은 문장은 다시 만들지 않는다. 키가 (텍스트+보이스+모델) 해시라 내용이 같으면 키가 같고,
올리기 전에 S3에 있는지만 확인한다. 캐릭터가 자주 쓰는 짧은 대꾸에서 특히 잘 맞는다.

실패는 통화를 막지 않는다 — 호출부가 None 을 받으면 음성 없이 진행한다.
"""

from __future__ import annotations

import hashlib
import logging

from app.config import Settings, get_settings
from app.services.storage import s3

logger = logging.getLogger(__name__)

# 한 번에 보낼 수 있는 길이 상한. 이보다 길면 잘라 보낸다(요금·지연 방어).
MAX_CHARS = 2000


def _cache_key(text: str, *, voice: str, model: str, speed: float) -> str:
    digest = hashlib.sha256(
        f"{model}|{voice}|{speed}|{text}".encode()
    ).hexdigest()[:32]
    # 보이스를 경로에 넣어 두면 나중에 캐릭터별 보이스가 생겨도 정리하기 쉽다.
    return s3.service_key("tts", voice, f"{digest}.mp3")


def _enabled(settings: Settings) -> bool:
    return bool(
        settings.tts_enabled
        and (settings.openai_api_key or "").strip()
        and s3.s3_enabled()
    )


async def synthesize_reply(text: str) -> str | None:
    """응답 텍스트의 음성 URL. 비활성·실패 시 None."""
    settings = get_settings()
    body = (text or "").strip()
    if not body or not _enabled(settings):
        return None

    if len(body) > MAX_CHARS:
        body = body[:MAX_CHARS]

    key = _cache_key(
        body, voice=settings.tts_voice, model=settings.tts_model, speed=settings.tts_speed
    )

    # 이미 만들어 둔 게 있으면 OpenAI 를 부르지 않는다.
    if s3.exists(key):
        return s3.public_url(key)

    try:
        audio = await _synthesize(body, settings)
    except Exception:
        logger.warning("tts.synthesize_failed model=%s", settings.tts_model, exc_info=True)
        return None

    try:
        return s3.put_bytes(key=key, content=audio, content_type="audio/mpeg")
    except s3.StorageError:
        logger.warning("tts.upload_failed key=%s", key, exc_info=True)
        return None


async def _synthesize(text: str, settings: Settings) -> bytes:
    from openai import AsyncOpenAI

    client = AsyncOpenAI(
        api_key=settings.openai_api_key,
        base_url=settings.openai_base_url,
        timeout=settings.tts_timeout_seconds,
    )
    response = await client.audio.speech.create(
        model=settings.tts_model,
        voice=settings.tts_voice,
        input=text,
        response_format="mp3",
        speed=settings.tts_speed,
    )
    return response.content
