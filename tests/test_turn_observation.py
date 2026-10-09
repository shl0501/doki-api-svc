"""턴 관찰(`observation`) 검사와 chat-svc 전달.

관찰은 덤이다 — 틀려도 턴은 간다(422 없음), 고치지 않고 버린다, 남기지 않는다.
이 파일은 검사기 규칙과 두 와이어(스트림 `messages:stream`, 옛 `/messages`)를 고정한다.
스트림 라우트·원장(user_message·fingerprint) 쪽은 `test_conversation_stream_api.py` 에 있다.
"""

from __future__ import annotations

import json
import logging

import httpx
import pytest

from app.api.schemas.chat_stream import ChatStreamRequest, OpeningStreamRequest
from app.api.schemas.conversation import SendMessageRequest
from app.api.schemas.dev_chat import DevChatStreamRequest
from app.config import Settings
from app.services.character import chat_svc
from app.services.character.chat_svc_http import ChatSvcRest
from app.services.chat_stream.observation import contract, sanitize_observation
from app.services.chat_stream.upstream import ChatSvcUpstream

# 정본 계약(ondevice-observation-handoff observation-contract-v1.json, 2026-10-09)의 공개 키
# 112개를 그대로 옮겨 둔다. 시험 때 handoff 폴더를 읽지 않는다 — 이 목록이 기준이다.
# 계약에 키가 더해지면 이 목록과 observation_contract.json 을 함께 갱신한다.
CANONICAL_KEYS = frozenset({
    "status.multiple_people", "presence.absent", "presence.returned",
    "screen.dark", "screen.bright",
    "face.smile", "face.frown", "face.mouth_open", "face.mouth_slightly_open",
    "face.mouth_corners_up", "face.mouth_corners_down", "face.mouth_stretched",
    "face.lips_pursed", "face.tongue_out", "face.mouth_covered", "face.eyes_covered",
    "face.eyes_uncovered",
    "eyes.closed", "eyes.one_closed", "eyes.wink", "eyes.narrowed",
    "eyes.blinking_often", "eyes.looking_aside",
    "brows.lowered", "brows.raised",
    "head.turned_away", "head.turned_slightly", "head.down", "head.up", "head.tilted",
    "head.nod", "head.shake",
    "position.very_close", "position.far", "position.cut_off", "position.at_edge",
    "hand.thumbs_up", "hand.thumbs_down", "hand.v_sign", "hand.open_palm", "hand.fist",
    "hand.point", "hand.middle_finger", "hand.ok", "hand.pinky", "hand.call",
    "hand.rock", "hand.finger_gun", "hand.l_sign", "hand.finger_heart",
    "hand.visible", "hand.wave",
    "hands.heart", "hands.palms_together", "hands.t_sign", "hands.x_sign",
    "hands.frame", "hands.touching",
    "body.arms_up", "body.leaning", "body.lying",
    "scene.eating", "scene.drinking", "scene.food_visible", "scene.drink_visible",
    "scene.brushing_teeth", "scene.in_vehicle", "scene.headphones",
    "scene.holding_instrument", "scene.instrument_visible", "scene.cooking",
    "scene.smoking", "scene.holding_game_device", "scene.game_device_visible",
    "scene.outdoors", "scene.book", "scene.makeup", "scene.phone_at_ear",
    "scene.cat", "scene.dog", "scene.pet",
    "sound.laugh", "sound.cough", "sound.sneeze", "sound.clap", "sound.finger_snap",
    "sound.sigh", "sound.hiccup", "sound.snore", "sound.nose_blow", "sound.singing",
    "sound.whistle", "sound.whisper", "sound.shout", "sound.crying", "sound.music",
    "sound.dog_bark", "sound.cat_meow", "sound.doorbell", "sound.knock",
    "sound.phone_ring", "sound.alarm", "sound.typing", "sound.eating",
    "sound.toothbrush", "sound.hair_dryer", "sound.vacuum", "sound.thunder",
    "sound.rain", "sound.siren",
    "device.phone_flat", "device.phone_shaking",
})
CANONICAL_EVENTS = frozenset({
    "presence.returned", "face.eyes_uncovered", "eyes.wink", "head.nod", "head.shake",
    "hand.wave",
    "sound.laugh", "sound.cough", "sound.sneeze", "sound.clap", "sound.finger_snap",
    "sound.sigh", "sound.hiccup", "sound.snore", "sound.nose_blow", "sound.singing",
    "sound.whistle", "sound.whisper", "sound.shout", "sound.crying", "sound.music",
    "sound.dog_bark", "sound.cat_meow", "sound.doorbell", "sound.knock",
    "sound.phone_ring", "sound.alarm", "sound.typing", "sound.eating",
    "sound.toothbrush", "sound.hair_dryer", "sound.vacuum", "sound.thunder",
    "sound.rain", "sound.siren",
})
CANONICAL_STATUS = frozenset({
    "status.multiple_people", "presence.absent", "screen.dark", "screen.bright",
})
CANONICAL_COUNTABLE = frozenset({
    "presence.returned", "face.mouth_open", "face.tongue_out", "eyes.closed",
    "eyes.wink", "hand.wave", "body.arms_up",
    "sound.laugh", "sound.cough", "sound.sneeze", "sound.sigh",
})
CANONICAL_WHERE = (
    "on_eyes", "on_mouth", "on_forehead", "on_chin", "on_cheek", "above_head",
    "beside_ear", "below_chin", "beside_face", "in_front_of_body", "hand_only",
)

# 계약 문서의 예시 그대로.
EXAMPLE = {
    "v": 1,
    "camera": "on",
    "items": [
        {"key": "face.mouth_open", "for_s": 2.4, "ago_s": 0.0, "count_5m": 2},
        {"key": "hand.open_palm", "for_s": 1.1, "ago_s": 0.0, "side": "right",
         "where": "on_mouth"},
        {"key": "head.nod", "ago_s": 3.2},
        {"key": "presence.returned", "ago_s": 8.5, "gap_s": 12},
    ],
}


def _obs(*items: dict, **top) -> dict:
    return {"v": 1, "camera": "on", "items": list(items), **top}


# ─────────────────── 옮겨 둔 계약 ───────────────────


def test_vendored_contract_matches_canonical_vocabulary():
    spec = contract()
    keys = spec["keys"]
    assert set(keys) == CANONICAL_KEYS
    assert {k for k, v in keys.items() if v["kind"] == "event"} == CANONICAL_EVENTS
    assert {k for k, v in keys.items() if v["kind"] == "status"} == CANONICAL_STATUS
    assert {k for k, v in keys.items() if v.get("countable")} == CANONICAL_COUNTABLE
    hand_single = {k for k in CANONICAL_KEYS if k.startswith("hand.")}
    assert {k for k, v in keys.items() if "side" in v.get("fields", ())} == hand_single
    assert {k for k, v in keys.items() if "where" in v.get("fields", ())} == hand_single
    assert {k for k, v in keys.items() if "gap_s" in v.get("fields", ())} == {
        "presence.returned"
    }
    assert spec["v"] == 1
    assert spec["camera"] == ["on", "off", "denied"]
    assert spec["side"] == ["left", "right"]
    assert tuple(spec["where"]) == CANONICAL_WHERE
    assert spec["limits"] == {
        "max_items": 12,
        "max_payload_bytes": 2048,
        "ago_s": [0.0, 20.0],
        "for_s": [0.0, 600.0],
        "count_5m": [2, 20],
        "gap_s": [5, 3600],
    }


# ─────────────────── 검사기 ───────────────────


def test_valid_example_passes_through_unchanged():
    assert sanitize_observation(EXAMPLE) == EXAMPLE


def test_optional_flags_and_nulls_pass_through():
    obs = _obs(
        {"key": "hand.visible", "ago_s": 0, "for_s": None, "side": None,
         "where": None, "weak": True, "repeat": False},
        {"key": "eyes.closed", "ago_s": 20, "for_s": 600, "count_5m": 20},
    )
    assert sanitize_observation(obs) == obs


def test_unknown_top_level_field_is_not_forwarded():
    obs = _obs({"key": "head.nod", "ago_s": 1.0}, debug="x")
    assert sanitize_observation(obs) == _obs({"key": "head.nod", "ago_s": 1.0})


@pytest.mark.parametrize(
    "bad_item",
    [
        {"key": "face.age_estimate", "ago_s": 0.0},  # 모르는 키
        {"key": "face.smile", "ago_s": 0.0, "confidence": 0.9},  # 모르는 필드
        {"key": "face.smile"},  # ago_s 없음
        {"key": "face.smile", "ago_s": 20.1},
        {"key": "face.smile", "ago_s": -0.1},
        {"key": "face.smile", "ago_s": True},  # bool 은 숫자가 아니다
        {"key": "face.smile", "ago_s": "1"},
        {"key": "face.smile", "ago_s": float("nan")},
        {"key": "face.smile", "ago_s": 0, "for_s": 600.1},
        {"key": "head.nod", "ago_s": 0, "for_s": 1.0},  # 사건엔 지속이 없다
        {"key": "hand.fist", "ago_s": 0, "side": "both"},
        {"key": "hand.fist", "ago_s": 0, "where": "on_nose"},
        {"key": "face.smile", "ago_s": 0, "side": "left"},  # hand.* 만 side
        {"key": "eyes.wink", "ago_s": 0, "count_5m": 1},
        {"key": "eyes.wink", "ago_s": 0, "count_5m": 21},
        {"key": "eyes.wink", "ago_s": 0, "count_5m": 2.5},
        {"key": "head.nod", "ago_s": 0, "count_5m": 3},  # 셀 수 없는 키
        {"key": "presence.returned", "ago_s": 0, "gap_s": 4},
        {"key": "presence.returned", "ago_s": 0, "gap_s": 3601},
        {"key": "sound.laugh", "ago_s": 0, "gap_s": 10},  # gap_s 는 returned 만
        {"key": "face.smile", "ago_s": 0, "weak": "yes"},
        {"key": "face.smile", "ago_s": 0, "repeat": 1},
        "face.smile",  # 객체가 아님
    ],
)
def test_invalid_item_is_dropped_and_rest_kept(bad_item, caplog):
    good = {"key": "head.nod", "ago_s": 1.0}
    with caplog.at_level(logging.WARNING):
        result = sanitize_observation(_obs(bad_item, good))
    assert result == _obs(good)
    # 로그에는 개수만, 내용은 없다.
    assert "observation_items_dropped dropped=1 kept=1" in caplog.text
    assert "face." not in caplog.text and "head.nod" not in caplog.text


def test_all_items_invalid_means_absent():
    assert sanitize_observation(_obs({"key": "nope", "ago_s": 0})) is None


@pytest.mark.parametrize(
    "raw, reason",
    [
        ({**EXAMPLE, "v": 2}, "version"),
        ({**EXAMPLE, "v": True}, "version"),
        ({**EXAMPLE, "v": "1"}, "version"),
        ({"camera": "on", "items": []}, "version"),
        ({**EXAMPLE, "camera": "maybe"}, "camera"),
        ({**EXAMPLE, "items": {"key": "head.nod"}}, "items"),
        ({"v": 1, "camera": "on"}, "items"),
        (_obs(*([{"key": "head.nod", "ago_s": 0}] * 13)), "too_many_items"),
        ([EXAMPLE], "not_object"),
        ("observation", "not_object"),
    ],
)
def test_malformed_observation_is_dropped_whole(raw, reason, caplog):
    with caplog.at_level(logging.WARNING):
        assert sanitize_observation(raw) is None
    assert f"chat_stream.observation_dropped reason={reason}" in caplog.text


def test_oversize_observation_is_dropped_before_parsing(caplog):
    # 항목은 모두 유효하지만 모르는 최상위 필드로 2048 바이트를 넘긴다 — 크기는 받은 그대로 잰다.
    raw = {**EXAMPLE, "pad": "가" * 700}
    assert len(json.dumps(raw, ensure_ascii=False, separators=(",", ":")).encode()) > 2048
    with caplog.at_level(logging.WARNING):
        assert sanitize_observation(raw) is None
    assert "reason=oversize" in caplog.text
    assert "가" not in caplog.text


def test_payload_at_byte_limit_is_accepted():
    item = {"key": "head.nod", "ago_s": 0}
    raw = _obs(item, pad="")
    base = len(json.dumps(raw, ensure_ascii=False, separators=(",", ":")).encode())
    raw["pad"] = "x" * (2048 - base)
    assert sanitize_observation(raw) == _obs(item)


@pytest.mark.parametrize("camera", ["off", "denied"])
def test_camera_not_on_means_absent(camera):
    assert sanitize_observation({**EXAMPLE, "camera": camera}) is None
    assert sanitize_observation({"v": 1, "camera": camera, "items": []}) is None


def test_empty_items_means_absent():
    assert sanitize_observation(_obs()) is None


def test_multiple_people_keeps_only_that_item():
    people = {"key": "status.multiple_people", "ago_s": 0, "for_s": 3.0}
    result = sanitize_observation(
        _obs({"key": "face.smile", "ago_s": 0}, people, {"key": "sound.laugh", "ago_s": 1})
    )
    assert result == _obs(people)


def test_absent_drops_body_facts_but_keeps_scene_and_sound():
    absent = {"key": "presence.absent", "ago_s": 0, "for_s": 10}
    kept = [
        absent,
        {"key": "sound.laugh", "ago_s": 2},
        {"key": "scene.outdoors", "ago_s": 0},
        {"key": "device.phone_flat", "ago_s": 0},
    ]  # 버릴 8개와 합쳐 상한 12개를 넘지 않게 둔다
    dropped = [
        {"key": key, "ago_s": 0}
        for key in (
            "face.smile", "eyes.closed", "brows.raised", "head.tilted",
            "hand.visible", "hands.heart", "body.leaning", "position.far",
        )
    ]
    assert sanitize_observation(_obs(*dropped, *kept)) == _obs(*kept)


def test_sanitizer_never_raises_on_unserializable_input():
    assert sanitize_observation({"v": 1, "camera": "on", "items": [object()]}) is None


# ─────────────────── 요청 스키마 ───────────────────


def test_stream_request_never_rejects_turn_because_of_observation():
    for raw in ("junk", 42, [1, 2], {"v": 9}, {**EXAMPLE, "camera": "off"}):
        body = ChatStreamRequest.model_validate(
            {"message": "hi", "client_message_id": "c-1", "observation": raw}
        )
        assert body.observation is None
    body = ChatStreamRequest.model_validate(
        {"message": "hi", "client_message_id": "c-1", "observation": EXAMPLE}
    )
    assert body.observation == EXAMPLE
    assert ChatStreamRequest(message="hi", client_message_id="c-1").observation is None


def test_legacy_and_dev_requests_sanitize_the_same_way():
    legacy = SendMessageRequest.model_validate({"message": "hi", "observation": EXAMPLE})
    assert legacy.observation == EXAMPLE
    assert SendMessageRequest.model_validate(
        {"message": "hi", "observation": {"v": 2}}
    ).observation is None
    dev = DevChatStreamRequest.model_validate(
        {"userMessage": "hi", "clientMessageId": "c", "observation": EXAMPLE}
    )
    assert dev.observation == EXAMPLE


def test_opening_request_still_forbids_observation():
    with pytest.raises(ValueError):
        OpeningStreamRequest.model_validate({"observation": EXAMPLE})


# ─────────────────── 와이어 ───────────────────


class _EmptyStream(httpx.AsyncByteStream):
    async def __aiter__(self):
        if False:  # pragma: no cover
            yield b""

    async def aclose(self) -> None:
        return None


@pytest.mark.asyncio
@pytest.mark.parametrize("observation", [EXAMPLE, None])
async def test_open_message_carries_observation_only_when_present(observation):
    captured: dict[str, object] = {}

    async def handler(request: httpx.Request) -> httpx.Response:
        captured["json"] = json.loads(request.content)
        return httpx.Response(
            200, headers={"Content-Type": "text/event-stream"}, stream=_EmptyStream()
        )

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    settings = Settings(_env_file=None, chat_svc_base_url="http://chat-svc.test")
    try:
        managed = await ChatSvcUpstream(client, settings).open_message(
            member_id=7,
            run_id="run_7",
            user_message="hello",
            client_message_id="client_7",
            tts_client_id=None,
            target_attempt=1,
            observation=observation,
        )
        await managed.aclose()
    finally:
        await client.aclose()
    expected: dict[str, object] = {
        "userMessage": "hello",
        "clientMessageId": "client_7",
        "targetAttempt": 1,
    }
    if observation is not None:
        expected["observation"] = observation
    assert captured["json"] == expected


@pytest.mark.asyncio
@pytest.mark.parametrize("observation", [EXAMPLE, None])
async def test_legacy_send_turn_carries_observation_only_when_present(observation):
    posted: list[dict] = []
    polls = {"count": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "POST":
            posted.append(json.loads(request.content))
            return httpx.Response(202)
        polls["count"] += 1
        messages = []
        if polls["count"] > 1:
            messages.append({"role": "character", "turnNo": 1, "text": "응"})
        return httpx.Response(
            200,
            json={"chapter": {"status": "ACTIVE"}, "turn": {"remaining": 5},
                  "messages": messages},
        )

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    settings = Settings(
        _env_file=None,
        chat_svc_base_url="http://chat-svc.test",
        chat_svc_internal_token="internal-token",
    )
    chat_svc.set_transport(ChatSvcRest(client, settings))
    try:
        assert await chat_svc.send_turn(
            1, "run-1", "안녕", observation=observation
        ) == ["응"]
    finally:
        chat_svc.set_transport(None)
        await client.aclose()
    assert len(posted) == 1
    assert posted[0]["userMessage"] == "안녕"
    if observation is None:
        assert "observation" not in posted[0]
    else:
        assert posted[0]["observation"] == observation


async def test_legacy_route_forwards_sanitized_observation_and_stores_none(
    client, db, monkeypatch
):
    """옛 `/messages` 도 관찰을 넘긴다. 이력 행에는 관찰이 남지 않는다."""
    from sqlalchemy import select

    from app.models import Character, ChattingHistory
    from tests.finalization_helpers import stub_run_identity

    db.add(Character(name="비비안 로웬", handle="vivian", chat_enabled=True))
    await db.flush()
    stub_run_identity(monkeypatch)
    seen: list[dict] = []

    async def ensure_run(*args, **kwargs):
        return "run-test"

    async def send_turn(*args, **kwargs):
        seen.append(kwargs)
        return ["응"]

    monkeypatch.setattr("app.services.character_chat.service.chat_svc.ensure_run", ensure_run)
    monkeypatch.setattr("app.services.character_chat.service.chat_svc.send_turn", send_turn)
    noisy = {**EXAMPLE, "items": [*EXAMPLE["items"], {"key": "face.age", "ago_s": 0}]}
    response = await client.post(
        "/api/v1/conversations/vivian/messages",
        json={"message": "안녕!", "observation": noisy},
    )
    assert response.status_code == 201, response.text
    assert seen[0]["observation"] == EXAMPLE
    rows = list(await db.scalars(select(ChattingHistory)))
    assert rows
    for row in rows:
        assert "face." not in (row.content or "")
        assert "observation" not in (row.content or "")
