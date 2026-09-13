"""커밋된 스트림 턴의 캐릭터 음성 재생(replay).

통화 중에는 소리가 WebRTC 로 지나가고 남지 않는다. 채팅 화면에서 그 턴을 다시 들으려면
voice-svc 배달 원장에 저장된 WAV 를 꺼내야 하는데, 그 자산은 공개 CDN 밖에 있다.

그래서 서명 URL 을 만들지 않고(ADR-0007 이 signed URL 을 미뤘다) **바이트를 이 요청이 직접
중계한다**. 앱은 Bearer 를 실어 받아 Blob 으로 재생한다 — 유출될 URL 자체가 생기지 않고,
소유권 검사는 다른 스트림 라우트와 같은 자리(`resolve_owned_turn`)에서 한 번만 한다.
"""

from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, HTTPException, Path, Request, Response, status

from app.api.routes.conversation_stream import get_stream_member_id
from app.config import get_settings
from app.db.session import AsyncSessionLocal
from app.services.chat_stream.context import resolve_owned_turn
from app.services.conversation_voice.voice_assets import (
    VoiceDeliveryClient,
    VoiceLookup,
    VoiceUnavailable,
)
from app.services.common.db_work_budget import db_work_session

router = APIRouter(prefix="/api/v1", tags=["conversation-voice"])
logger = logging.getLogger(__name__)


def _coded_error(
    status_code: int, code: str, *, retryable: bool = False
) -> HTTPException:
    detail: dict[str, object] = {"code": code}
    if retryable:
        detail["retryable"] = True
    return HTTPException(status_code=status_code, detail=detail)


def _voice_client(request: Request) -> VoiceDeliveryClient:
    """lifespan 이 배선한 클라이언트. 없으면(lifespan 없는 테스트) 설정만 보는 일회용."""
    client = getattr(request.app.state, "voice_delivery_client", None)
    if client is None:
        client = VoiceDeliveryClient(None, get_settings())
    return client


async def _turn_voice(
    request: Request,
    member_id: int,
    character_ref: str,
    turn_id: str,
    *,
    seq: int | None = None,
) -> tuple[int, VoiceLookup]:
    """소유권을 확인하고 이 턴의 재생 가능한 파트를 찾는다. `(turn_no, lookup)`."""
    async with db_work_session(session_factory=AsyncSessionLocal) as db:
        _character, turn = await resolve_owned_turn(
            db, member_id=member_id, character_ref=character_ref, turn_id=turn_id
        )
        run_id = turn.chat_svc_run_id
        turn_no = turn.committed_turn_no
    # 오프닝이 턴 0 을 커밋하므로 참·거짓으로 보면 안 된다 — 0 은 "아직"이 아니라 첫 마디다.
    if turn_no is None:
        raise _coded_error(status.HTTP_409_CONFLICT, "VOICE_TURN_NOT_READY")
    client = _voice_client(request)
    if not client.configured:
        raise _coded_error(
            status.HTTP_503_SERVICE_UNAVAILABLE, "VOICE_REPLAY_UNAVAILABLE"
        )
    assert run_id is not None  # resolve_owned_turn 이 빈 run 을 404 로 걸렀다
    try:
        lookup = await client.lookup(run_id=run_id, turn_ref=str(turn_no), seq=seq)
    except VoiceUnavailable as exc:
        raise _coded_error(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            "VOICE_SERVICE_UNAVAILABLE",
            retryable=True,
        ) from exc
    if not lookup.parts:
        if lookup.pending:
            raise _coded_error(
                status.HTTP_409_CONFLICT, "VOICE_TURN_NOT_READY", retryable=True
            )
        raise _coded_error(status.HTTP_404_NOT_FOUND, "VOICE_TURN_NOT_FOUND")
    return turn_no, lookup


@router.get("/conversations/{character_ref}/turns/{turn_id}/voice")
async def turn_voice_manifest(
    request: Request,
    character_ref: str,
    turn_id: str,
    member_id: int = Depends(get_stream_member_id),
) -> dict[str, object]:
    turn_no, lookup = await _turn_voice(request, member_id, character_ref, turn_id)
    return {
        "turn_no": turn_no,
        "parts": [
            {
                "seq": part.seq,
                "url": (
                    f"/api/v1/conversations/{character_ref}/turns/{turn_id}"
                    f"/voice/parts/{part.seq}"
                ),
            }
            for part in lookup.parts
        ],
    }


@router.get("/conversations/{character_ref}/turns/{turn_id}/voice/parts/{seq}")
async def turn_voice_part(
    request: Request,
    character_ref: str,
    turn_id: str,
    seq: int = Path(ge=0),
    member_id: int = Depends(get_stream_member_id),
) -> Response:
    _turn_no, lookup = await _turn_voice(
        request, member_id, character_ref, turn_id, seq=seq
    )
    part = next((item for item in lookup.parts if item.seq == seq), None)
    if part is None:
        raise _coded_error(status.HTTP_404_NOT_FOUND, "VOICE_TURN_NOT_FOUND")
    client = _voice_client(request)
    try:
        content = await client.read_asset(part.asset_id)
    except VoiceUnavailable as exc:
        raise _coded_error(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            "VOICE_SERVICE_UNAVAILABLE",
            retryable=True,
        ) from exc
    if content is None:
        # 원장은 저장됐다고 했는데 본문이 아직 없다. 경쟁이므로 다시 시도하면 된다.
        raise _coded_error(
            status.HTTP_409_CONFLICT, "VOICE_TURN_NOT_READY", retryable=True
        )
    settings = get_settings()
    return Response(
        content=content,
        media_type="audio/wav",
        headers={
            "Cache-Control": f"private, max-age={settings.voice_replay_cache_seconds}",
            "X-Chat-Turn-Id": turn_id,
        },
    )
