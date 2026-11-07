"""캐릭터가 먼저 건네는 한마디(`call_aside`) — 제한·되돌리기·서명 토큰."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from app.models import CallFinalizationIntent, Character, Member, MemberCharacter, VideoChatting
from app.models.chatting.chat_stream_turn import ChatStreamTurn
from app.services import app_settings
from app.services.conversation import call_aside
from app.services.conversation.call_aside import (
    AsideRejected,
    react,
    sign_aside,
    verified_asides,
    with_asides,
)
from app.services.character.chat_svc_http import ChatSvcClients
from tests.app_settings_seed import set_app_setting

#: fixture 가 넣는 가짜 chat-svc 묶음. `_react` 가 진입점처럼 넘긴다.
_CHAT: ChatSvcClients | None = None

HEART = {"v": 1, "camera": "on", "items": [{"key": "hand.finger_heart", "ago_s": 0.5}]}
SMILE = {"v": 1, "camera": "on", "items": [{"key": "face.smile", "ago_s": 0.0, "for_s": 3.0}]}


class _Response:
    def __init__(self, status_code: int, body: dict | None = None) -> None:
        self.status_code = status_code
        self._body = body or {}

    def json(self):
        return self._body


@pytest.fixture
def chat(monkeypatch):
    state = SimpleNamespace(turn_limit=10, calls=[], status=200, dialogue="어? 하트예요?")

    async def liveness(chat, member_id, run_id):
        return SimpleNamespace(state="usable", turn_limit=state.turn_limit)

    class Rest:
        async def post(self, path, *, member_id, json, timeout=None, extra_headers=None):
            # 시한은 aside 클라이언트의 것이다 — 호출 자리는 시한을 넘기지 않는다.
            assert timeout is None
            state.calls.append((path, json))
            return _Response(state.status, {"dialogue": state.dialogue})

    class Unused:
        async def post(self, *args, **kwargs):
            raise AssertionError("aside 는 aside 클라이언트로만 보낸다")

    monkeypatch.setattr(call_aside.chat_svc, "run_liveness", liveness)
    monkeypatch.setattr(
        __import__(__name__, fromlist=["_CHAT"]),
        "_CHAT",
        ChatSvcClients(lookup=Unused(), turn=Unused(), aside=Rest(), recovery=Unused()),
    )
    return state


async def _call(db, *, call_id: int = 7) -> VideoChatting:
    db.add(Member(id=42, nickname="owner"))
    character = Character(name="캐릭터", handle="luna", chat_enabled=True)
    db.add(character)
    await db.flush()
    pair = MemberCharacter(member_id=42, character_id=character.id)
    db.add(pair)
    await db.flush()
    call = VideoChatting(
        id=call_id, member_id=42, character_id=character.id,
        member_character_id=pair.id, status="active",
    )
    db.add(call)
    await db.flush()
    db.add(CallFinalizationIntent(call_id=call_id, run_id="run-1"))
    await db.commit()
    return call


async def _react(db, observation=HEART, *, call_id: int = 7):
    return await react(_CHAT, db, member_id=42, call_id=call_id, observation=observation, tts_client_id="tts-1")


async def _rewind(db, call_id: int = 7, seconds: int = 31) -> None:
    call = await db.get(VideoChatting, call_id)
    call.aside_last_at = datetime.now(timezone.utc) - timedelta(seconds=seconds)
    await db.commit()


async def test_reacts_to_an_allowed_action_and_signs_the_line(db, chat):
    await _call(db)

    result = await _react(db)

    assert result.dialogue == "어? 하트예요?"
    assert result.key == "hand.finger_heart"
    assert result.remaining == 1  # 스테이지 기본 2번
    [(path, payload)] = chat.calls
    assert path.endswith("/run-1/aside")
    assert payload == {"observation": HEART, "ttsClientId": "tts-1"}
    [aside] = verified_asides([result.token], call_id=7)
    assert aside["key"] == "hand.finger_heart" and aside["text"] == "어? 하트예요?"


async def test_natural_expressions_do_not_trigger(db, chat):
    await _call(db)
    with pytest.raises(AsideRejected) as caught:
        await _react(db, SMILE)
    assert caught.value.code == "NO_REACTABLE_ACTION"
    assert chat.calls == []


async def test_interval_applies_to_every_call(db, chat):
    chat.turn_limit = None  # 여자친구 통화
    await _call(db)
    await _react(db)
    with pytest.raises(AsideRejected) as caught:
        await _react(db)
    assert caught.value.code == "REACTION_TOO_SOON"


async def test_stage_call_has_a_count_limit(db, chat):
    await _call(db)
    await _react(db)
    await _rewind(db)
    second = await _react(db)
    assert second.remaining == 0
    await _rewind(db)
    with pytest.raises(AsideRejected) as caught:
        await _react(db)
    assert caught.value.code == "REACTION_LIMIT_REACHED"


async def test_girlfriend_call_is_not_counted(db, chat):
    chat.turn_limit = None
    await _call(db)
    for _ in range(4):
        result = await _react(db)
        assert result.remaining is None
        await _rewind(db)
    assert (await db.get(VideoChatting, 7)).aside_count == 4


async def test_failed_generation_gives_the_reaction_back(db, chat):
    await _call(db)
    chat.status = 409
    with pytest.raises(AsideRejected) as caught:
        await _react(db)
    assert caught.value.code == "REACTION_NOT_NOW"
    call = await db.get(VideoChatting, 7)
    await db.refresh(call)
    assert call.aside_count == 0 and call.aside_last_at is None
    chat.status = 200
    assert (await _react(db)).dialogue  # 간격에 막히지 않는다


async def test_no_reaction_while_a_turn_is_in_flight(db, chat):
    await _call(db)
    db.add(ChatStreamTurn(
        member_id=42, character_id=1, chatting_room_id=1, client_message_id="m-1",
        user_message="hi", status="streaming", video_chatting_id=7,
    ))
    await db.commit()
    with pytest.raises(AsideRejected) as caught:
        await _react(db)
    assert caught.value.code == "REACTION_NOT_NOW"
    assert chat.calls == []


async def test_switch_turns_it_off(db, chat):
    await _call(db)
    await set_app_setting(db, "call.reaction.enabled", "false")
    await db.commit()
    with pytest.raises(AsideRejected) as caught:
        await _react(db)
    assert caught.value.code == "REACTION_DISABLED"


def test_tokens_are_bound_to_the_call_and_expire():
    token = sign_aside(call_id=7, key="hand.wave", text="안녕~", at=1_000)
    assert verified_asides([token], call_id=7, now=1_010) == [
        {"key": "hand.wave", "ago_s": 10, "text": "안녕~"}
    ]
    assert verified_asides([token], call_id=8, now=1_010) == []
    assert verified_asides([token], call_id=7, now=1_000 + 601) == []
    forged = token.split(".")[0] + ".AAAA"
    assert verified_asides([forged, "garbage"], call_id=7, now=1_010) == []


def test_asides_ride_on_the_turn_observation():
    asides = [{"key": "hand.wave", "ago_s": 3.0, "text": "안녕~"}]
    assert with_asides(HEART, asides) == {**HEART, "asides": asides}
    assert with_asides(None, asides) == {"v": 1, "camera": "off", "items": [], "asides": asides}
    assert with_asides(HEART, []) is HEART
