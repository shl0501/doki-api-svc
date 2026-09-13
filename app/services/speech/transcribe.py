"""통화에서 말한 것을 글로 바꾼다.

**왜 서버인가** — iOS 는 `SFSpeechRecognizer` 로 기기에서 끝낼 수 있지만 안드로이드는
그 API 가 없다. 플랫폼마다 따로 만들면 인식 품질도 갈라져, 같은 말을 해도 기기에
따라 다른 문장이 들어간다. 한 벌로 두면 모델을 바꿀 때도 서버만 고치면 된다.

**왜 게이트웨이를 안 거치나** — 게이트웨이는 `sendonly` 라 사용자 음성을 받는 길이
없다. 그 경로를 뚫는 것보다 앱이 녹음해서 HTTP 로 올리는 쪽이 훨씬 작다. 발화가
10초 안쪽이라 스트리밍이 아니어도 된다.
"""

from __future__ import annotations

import logging

from openai import AsyncOpenAI

from app.config import get_settings

logger = logging.getLogger("dokilabs.speech")

#: 한 번에 받을 녹음의 최대 크기. 통화 발화는 10초 안쪽이라 넉넉하다.
#: 이보다 크면 잘못 눌러 계속 녹음된 것으로 보고 거절한다 — 그대로 올리면
#: 전사 비용과 시간이 사용자가 기다릴 수 없는 만큼 커진다.
MAX_AUDIO_BYTES = 8 * 1024 * 1024


class TranscriptionUnavailable(RuntimeError):
    """전사기를 쓸 수 없다. 앱은 자판으로 떨어진다."""


async def transcribe(audio: bytes, *, filename: str) -> str:
    """녹음을 글로 바꾼다. 실패하면 TranscriptionUnavailable.

    빈 문자열을 돌려줄 수 있다 — 아무 말도 없이 눌렀다 뗀 경우다. 그건 오류가
    아니므로 호출부가 그대로 두고 아무것도 채우지 않으면 된다.
    """
    settings = get_settings()
    api_key = (settings.openai_api_key or "").strip()
    if not api_key:
        raise TranscriptionUnavailable("OPENAI_API_KEY가 없습니다")

    client = AsyncOpenAI(
        api_key=api_key,
        base_url=settings.openai_base_url,
        timeout=settings.stt_timeout_seconds,
        max_retries=1,
    )
    try:
        result = await client.audio.transcriptions.create(
            model=settings.stt_model,
            file=(filename, audio),
            # 한국어로 못박는다. 자동 감지에 맡기면 짧은 발화에서 영어나 일본어로
            # 새는 일이 있고, 이 앱의 대화는 전부 한국어다.
            language="ko",
            # 통화 맥락을 힌트로 준다. 같은 소리라도 대화체로 읽게 만든다.
            prompt="친구와 나누는 편한 대화입니다.",
        )
    except Exception as error:  # noqa: BLE001
        logger.warning("stt.failed bytes=%d", len(audio), exc_info=True)
        raise TranscriptionUnavailable(str(error)) from error

    text = (getattr(result, "text", "") or "").strip()
    logger.info("stt.done bytes=%d chars=%d", len(audio), len(text))
    return text
