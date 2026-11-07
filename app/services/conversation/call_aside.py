"""통화 중 캐릭터가 사용자 행동을 보고 먼저 건네는 한마디(aside).

사용자가 말없이 손가락 하트·손 흔들기 같은 행동을 하면 앱이 `POST /calls/{id}/reaction` 을
부르고, 여기서 제한을 확인한 뒤 chat-svc `/v1/runs/{run}/aside` 로 짧은 한마디를 만든다.
턴을 쓰지 않는다 — 첫 인사처럼 턴 예산과 웹 하루 답장 상한 밖이다.

제한(설정 `call.reaction.*`, 서버가 센다):

- 반응하는 행동은 `call.reaction.keys` 에 있는 것만. 웃음·끄덕임처럼 대화 중 저절로 나오는 것은 뺀다.
- 한마디 사이 `min_interval_seconds`. 여자친구·스테이지 공통.
- 턴 제한이 있는 스테이지 통화만 한 판에 `stage_max` 번. 여자친구 통화는 시간으로 과금해 세지 않는다.
- 진행 중인 턴이 있으면 거절한다. 사용자가 이미 말을 시작했으면 먼저 건넬 말은 늦었다.

남기는 것: 통화 행의 수(`aside_count`)와 마지막 시각(`aside_last_at`)뿐이다. 무엇을 보고 무슨
말을 했는지는 DB·로그에 남기지 않는다(관찰 원칙). 다음 턴이 그 말을 알아야 하므로 응답에
서명한 토큰을 주고, 앱이 다음 발화에 실어 오면 검증해서 관찰의 `asides` 로 chat-svc 에 넘긴다.
"""

from __future__ import annotations

from app.services.character.chat_svc_http import ChatSvcClients
import base64
import hashlib
import hmac
import json
import logging
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import and_, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.errors import DomainError
from app.models import CallFinalizationIntent, VideoChatting
from app.models.chatting.chat_stream_turn import ChatStreamTurn, StreamTurnStatus
from app.models.chatting.video_chatting import VideoChattingStatus
from app.services import app_settings
from app.services.character import chat_svc
from app.services.character.chat_svc_http import ChatSvcRest

logger = logging.getLogger(__name__)

#: 관찰 항목이 이보다 오래됐으면 먼저 건네기엔 늦었다.
MAX_TRIGGER_AGE_S = 3.0
#: 토큰은 이 시간 안의 다음 발화에서만 쓴다.
TOKEN_TTL_S = 600
MAX_TOKENS_PER_TURN = 3
MAX_ASIDE_CHARS = 200


class AsideRejected(DomainError):
    """먼저 건네는 한마디 거절. 상태·코드는 자리마다 다르다. 응답 `{code}`."""

    detail_form = "object"

    def __init__(self, status_code: int, code: str) -> None:
        self.status_code = status_code
        self.code = code
        super().__init__()
        self.args = (code,)


@dataclass(frozen=True)
class AsideResult:
    dialogue: str
    key: str
    token: str
    #: 스테이지에서 남은 수. 여자친구 통화는 None.
    remaining: int | None


# ---- 서명 토큰 -------------------------------------------------------------


def _signing_key() -> bytes:
    return hmac.new(
        get_settings().jwt_secret.encode("utf-8"), b"call-aside-v1", hashlib.sha256
    ).digest()


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def sign_aside(*, call_id: int, key: str, text: str, at: float | None = None) -> str:
    body = json.dumps(
        {"c": call_id, "k": key, "t": text, "at": int(at if at is not None else time.time())},
        ensure_ascii=False,
        separators=(",", ":"),
    ).encode("utf-8")
    signature = hmac.new(_signing_key(), body, hashlib.sha256).digest()
    return f"{_b64(body)}.{_b64(signature)}"


def verified_asides(
    tokens: list[str] | None, *, call_id: int | None, now: float | None = None
) -> list[dict[str, Any]]:
    """다음 발화에 실려 온 토큰을 검증해 chat-svc 관찰 `asides` 모양으로 바꾼다.

    서명이 틀리거나, 다른 통화 것이거나, 오래된 토큰은 조용히 버린다 — 턴을 막지 않는다.
    """
    if not tokens or call_id is None:
        return []
    current = now if now is not None else time.time()
    out: list[dict[str, Any]] = []
    for token in tokens[:MAX_TOKENS_PER_TURN]:
        try:
            body_part, signature_part = token.split(".", 1)
            body = _unb64(body_part)
            expected = hmac.new(_signing_key(), body, hashlib.sha256).digest()
            if not hmac.compare_digest(expected, _unb64(signature_part)):
                continue
            data = json.loads(body)
        except (ValueError, TypeError):
            continue
        if not isinstance(data, dict) or data.get("c") != call_id:
            continue
        at, key, text = data.get("at"), data.get("k"), data.get("t")
        if not isinstance(at, int) or not isinstance(key, str) or not isinstance(text, str):
            continue
        age = current - at
        if age < -5 or age > TOKEN_TTL_S:
            continue
        out.append({"key": key, "ago_s": max(0.0, round(age, 1)), "text": text})
    return out


def with_asides(observation: dict[str, Any] | None, asides: list[dict[str, Any]]) -> dict[str, Any] | None:
    """검증한 asides 를 chat-svc 로 넘길 관찰에 얹는다. 카메라가 꺼진 턴이면 asides 만 싣는다."""
    if not asides:
        return observation
    base = dict(observation) if observation else {"v": 1, "camera": "off", "items": []}
    base["asides"] = asides
    return base


# ---- 반응 -----------------------------------------------------------------


def _trigger(observation: dict[str, Any] | None, keys: frozenset[str]) -> dict[str, Any] | None:
    if not observation:
        return None
    for item in observation.get("items", []):
        if item.get("key") in keys and item.get("ago_s", 99) <= MAX_TRIGGER_AGE_S:
            return item
    return None


async def _has_unfinished_turn(db: AsyncSession, call_id: int) -> bool:
    row = await db.scalar(
        select(ChatStreamTurn.id)
        .where(
            ChatStreamTurn.video_chatting_id == call_id,
            ChatStreamTurn.status.in_(
                (StreamTurnStatus.PENDING.value, StreamTurnStatus.STREAMING.value)
            ),
        )
        .limit(1)
    )
    return row is not None


async def react(
    chat: ChatSvcClients,
    db: AsyncSession,
    *,
    member_id: int,
    call_id: int,
    observation: dict[str, Any] | None,
    tts_client_id: str | None,
) -> AsideResult:
    if not await app_settings.get(db, app_settings.CALL_REACTION_ENABLED):
        raise AsideRejected(404, "REACTION_DISABLED")
    keys = await app_settings.get(db, app_settings.CALL_REACTION_KEYS)
    interval = await app_settings.get(db, app_settings.CALL_REACTION_MIN_INTERVAL)
    stage_max = await app_settings.get(db, app_settings.CALL_REACTION_STAGE_MAX)

    call = await db.get(VideoChatting, call_id)
    if call is None or call.member_id != member_id:
        raise AsideRejected(404, "CALL_NOT_FOUND")
    intent = await db.get(CallFinalizationIntent, call_id)
    if (
        call.status != VideoChattingStatus.ACTIVE
        or intent is None
        or not intent.run_id
        or intent.end_requested_at is not None
        or intent.completed_at is not None
    ):
        raise AsideRejected(409, "CALL_NOT_ACTIVE")
    trigger = _trigger(observation, keys)
    if trigger is None:
        raise AsideRejected(422, "NO_REACTABLE_ACTION")
    if await _has_unfinished_turn(db, call_id):
        raise AsideRejected(409, "REACTION_NOT_NOW")

    liveness = await chat_svc.run_liveness(chat, member_id, intent.run_id)
    if liveness.state != "usable":
        raise AsideRejected(409, "CALL_NOT_ACTIVE")
    staged = liveness.turn_limit is not None

    # 예약: 간격·횟수를 조건부 UPDATE 하나로 확인하고 올린다(동시 요청이 둘 다 통과하지 않는다).
    now = datetime.now(timezone.utc)
    previous_at = call.aside_last_at
    conditions = [
        VideoChatting.id == call_id,
        VideoChatting.member_id == member_id,
        VideoChatting.status == VideoChattingStatus.ACTIVE.value,
        or_(
            VideoChatting.aside_last_at.is_(None),
            VideoChatting.aside_last_at <= now - timedelta(seconds=interval),
        ),
    ]
    if staged:
        conditions.append(VideoChatting.aside_count < stage_max)
    reserved = await db.scalar(
        update(VideoChatting)
        .where(and_(*conditions))
        .values(aside_count=VideoChatting.aside_count + 1, aside_last_at=now)
        .returning(VideoChatting.aside_count)
        .execution_options(synchronize_session=False)
    )
    await db.commit()
    if reserved is None:
        await db.refresh(call)
        if staged and call.aside_count >= stage_max:
            raise AsideRejected(429, "REACTION_LIMIT_REACHED")
        raise AsideRejected(429, "REACTION_TOO_SOON")

    try:
        dialogue = await _generate(
            chat,
            member_id=member_id,
            run_id=intent.run_id,
            trigger=trigger,
            tts_client_id=tts_client_id,
        )
    except AsideRejected:
        await _refund(db, call_id=call_id, previous_at=previous_at)
        raise
    logger.info("call_aside.reacted call_id=%s count=%s staged=%s", call_id, reserved, staged)
    return AsideResult(
        dialogue=dialogue,
        key=trigger["key"],
        token=sign_aside(call_id=call_id, key=trigger["key"], text=dialogue),
        remaining=max(0, stage_max - reserved) if staged else None,
    )


async def _refund(db: AsyncSession, *, call_id: int, previous_at: datetime | None) -> None:
    await db.execute(
        update(VideoChatting)
        .where(VideoChatting.id == call_id, VideoChatting.aside_count > 0)
        .values(aside_count=VideoChatting.aside_count - 1, aside_last_at=previous_at)
        .execution_options(synchronize_session=False)
    )
    await db.commit()


async def _generate(
    chat: ChatSvcClients,
    *, member_id: int, run_id: str, trigger: dict[str, Any], tts_client_id: str | None
) -> str:
    payload: dict[str, Any] = {"observation": {"v": 1, "camera": "on", "items": [trigger]}}
    if tts_client_id:
        payload["ttsClientId"] = tts_client_id
    # 통화 중 짧은 한마디라 턴 예산보다 짧은 시한의 클라이언트(aside)로 보낸다.
    res = await chat.aside.post(
        ChatSvcRest.run_path(run_id, "aside"),
        member_id=member_id,
        json=payload,
    )
    if res is None:
        raise AsideRejected(502, "CHAT_STREAM_UNAVAILABLE")
    if res.status_code == 409:
        raise AsideRejected(409, "REACTION_NOT_NOW")
    if res.status_code != 200:
        logger.warning("call_aside.chat_svc status=%s", res.status_code)
        raise AsideRejected(502, "CHAT_STREAM_UNAVAILABLE")
    try:
        dialogue = res.json().get("dialogue")
    except ValueError:
        dialogue = None
    if not isinstance(dialogue, str) or not dialogue.strip():
        raise AsideRejected(502, "CHAT_STREAM_UNAVAILABLE")
    return dialogue.strip()[:MAX_ASIDE_CHARS]
