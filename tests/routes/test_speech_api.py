"""통화 받아쓰기 창구.

호출 하나가 곧 OpenAI 과금이라, 여기서 보는 것은 "잘 받아쓰는가"가 아니라
**아무나 부를 수 없는가**다. 전사기는 대역으로 바꾼다 — 실제로 부르면 테스트가
외부 서비스에 묶이고 요금이 나간다.
"""

from datetime import datetime, timezone

import pytest

from app.models.chatting.chatting_room import ChattingRoom
from app.models.character.character import Character
from app.models.member.member import Member
from app.models.member.member_character import MemberCharacter
from app.models.chatting.video_chatting import VideoChatting
from app.services.auth import create_access_token
from app.services.speech.transcribe import TranscriptionUnavailable

URL = "/api/v1/speech/transcribe"


def _auth(mid):
    return {"Authorization": f"Bearer {create_access_token(mid)}"}


def _audio(content=b"fake-audio-bytes"):
    return {"audio": ("speech.m4a", content, "audio/m4a")}


@pytest.fixture(autouse=True)
def stub_transcribe(monkeypatch):
    """전사기 대역. 부른 횟수를 세어 "부르지 않았다"를 검증할 수 있게 한다."""

    calls: list[tuple[int, str | None]] = []

    async def fake(audio: bytes, *, filename: str, language: str | None = None) -> str:
        calls.append((len(audio), language))
        return "안녕하세요"

    monkeypatch.setattr("app.api.routes.speech.transcribe", fake)
    return calls


async def _seed_call(db, *, member_id=1, status="active", character_id=1, call_id=1):
    """회원·캐릭터·통화 한 벌. 통화 상태만 바꿔 가며 쓴다.

    회원 status 를 `guest` 로 둔다 — 이 기능이 열려야 하는 대상이 게스트라서다.
    """
    if await db.get(Member, member_id) is None:
        db.add(Member(id=member_id, status="guest"))
    if await db.get(Character, character_id) is None:
        db.add(Character(id=character_id, name="캐릭터"))
    await db.flush()

    mc = MemberCharacter(member_id=member_id, character_id=character_id)
    db.add(mc)
    await db.flush()
    db.add(
        ChattingRoom(
            member_character_id=mc.id, member_id=member_id, character_id=character_id
        )
    )

    db.add(
        VideoChatting(
            id=call_id,
            member_character_id=mc.id,
            character_id=character_id,
            member_id=member_id,
            status=status,
            started_at=datetime.now(timezone.utc),
        )
    )
    await db.flush()
    return call_id


# ── 통화에 묶여 있는가 ────────────────────────────────────────────


async def test_guest_can_transcribe_during_a_live_call(client, db, stub_transcribe):
    """게스트도 체험 통화 중에는 음성 입력이 되어야 한다 — 이게 이 기능의 목적이다."""
    call_id = await _seed_call(db, member_id=1, status="active")

    response = await client.post(
        URL, files=_audio(), data={"call_id": call_id}, headers=_auth(1)
    )
    assert response.status_code == 200, response.text
    assert response.json()["text"] == "안녕하세요"
    assert len(stub_transcribe) == 1


async def test_spoken_language_hint_is_forwarded(client, db, stub_transcribe):
    call_id = await _seed_call(db, member_id=1, status="active")

    response = await client.post(
        URL,
        files=_audio(),
        data={"call_id": call_id, "language": "en-US"},
        headers=_auth(1),
    )

    assert response.status_code == 200, response.text
    assert stub_transcribe == [(len(b"fake-audio-bytes"), "en-US")]


async def test_invalid_spoken_language_is_rejected_before_billing(
    client, db, stub_transcribe
):
    call_id = await _seed_call(db, member_id=1, status="active")

    response = await client.post(
        URL,
        files=_audio(),
        data={"call_id": call_id, "language": "../../ko"},
        headers=_auth(1),
    )

    assert response.status_code == 422
    assert stub_transcribe == []


async def test_ended_call_cannot_transcribe(client, db, stub_transcribe):
    """끝난 통화 id 로 영원히 전사를 부를 수 있으면 통화에 묶은 의미가 없다."""
    call_id = await _seed_call(db, member_id=1, status="ended")

    response = await client.post(
        URL, files=_audio(), data={"call_id": call_id}, headers=_auth(1)
    )
    assert response.status_code == 403
    assert response.json()["detail"]["code"] == "CALL_NOT_ACTIVE"
    assert stub_transcribe == [], "과금되는 호출이 나갔다"


async def test_someone_elses_call_cannot_transcribe(client, db, stub_transcribe):
    """남의 활성 통화 id 를 찍어 쓰는 길을 막는다."""
    call_id = await _seed_call(db, member_id=1, status="active")
    db.add(Member(id=2, status="guest"))
    await db.flush()

    response = await client.post(
        URL, files=_audio(), data={"call_id": call_id}, headers=_auth(2)
    )
    assert response.status_code == 403
    assert stub_transcribe == []


async def test_unknown_call_cannot_transcribe(client, db, stub_transcribe):
    await _seed_call(db, member_id=1, status="active")

    response = await client.post(
        URL, files=_audio(), data={"call_id": 99999}, headers=_auth(1)
    )
    assert response.status_code == 403
    assert stub_transcribe == []


async def test_call_id_is_required(client, db, stub_transcribe):
    """빠뜨리면 통과되는 게이트는 게이트가 아니다."""
    await _seed_call(db, member_id=1, status="active")

    response = await client.post(URL, files=_audio(), headers=_auth(1))
    assert response.status_code == 422
    assert stub_transcribe == []


async def test_anonymous_cannot_transcribe(client, db, stub_transcribe):
    call_id = await _seed_call(db, member_id=1, status="active")

    response = await client.post(URL, files=_audio(), data={"call_id": call_id})
    assert response.status_code in (401, 403)
    assert stub_transcribe == []


# ── 입력 검사 ─────────────────────────────────────────────────────


async def test_empty_recording_is_400_and_costs_nothing(client, db, stub_transcribe):
    """아무것도 없는 녹음을 올려 과금을 태울 수 있으면 안 된다."""
    call_id = await _seed_call(db, member_id=1, status="active")

    response = await client.post(
        URL, files=_audio(b""), data={"call_id": call_id}, headers=_auth(1)
    )
    assert response.status_code == 400
    assert stub_transcribe == []


async def test_oversized_recording_is_rejected_before_billing(client, db, stub_transcribe, monkeypatch):
    """잘못 눌러 계속 녹음된 것을 그대로 올리면 비용과 대기가 감당이 안 된다."""
    monkeypatch.setattr("app.api.routes.speech.MAX_AUDIO_BYTES", 16)
    call_id = await _seed_call(db, member_id=1, status="active")

    response = await client.post(
        URL, files=_audio(b"x" * 64), data={"call_id": call_id}, headers=_auth(1)
    )
    assert response.status_code == 413
    assert stub_transcribe == []


# ── 실패를 어떻게 알리는가 ────────────────────────────────────────


async def test_provider_failure_does_not_leak_the_reason(client, db, monkeypatch):
    """키 부재나 공급사 오류가 그대로 앱에 뜰 이유가 없다."""

    async def boom(
        audio: bytes, *, filename: str, language: str | None = None
    ) -> str:
        raise TranscriptionUnavailable("OPENAI_API_KEY가 없습니다")

    monkeypatch.setattr("app.api.routes.speech.transcribe", boom)
    call_id = await _seed_call(db, member_id=1, status="active")

    response = await client.post(
        URL, files=_audio(), data={"call_id": call_id}, headers=_auth(1)
    )
    assert response.status_code == 503
    assert "OPENAI" not in response.text
    assert "자판" in response.json()["detail"]


async def test_silence_returns_empty_text_not_an_error(client, db, monkeypatch):
    """말 없이 눌렀다 뗀 경우다. 오류가 아니므로 앱은 입력창을 그대로 둔다."""

    async def silent(
        audio: bytes, *, filename: str, language: str | None = None
    ) -> str:
        return ""

    monkeypatch.setattr("app.api.routes.speech.transcribe", silent)
    call_id = await _seed_call(db, member_id=1, status="active")

    response = await client.post(
        URL, files=_audio(), data={"call_id": call_id}, headers=_auth(1)
    )
    assert response.status_code == 200
    assert response.json() == {"text": ""}
