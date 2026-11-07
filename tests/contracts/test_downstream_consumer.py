"""api-svc 클라이언트가 하위 서비스 계약대로 보내고 읽는다 (ADR-0035 X3).

엔드포인트마다 실제 api-svc 함수를 가짜 전송(`httpx.MockTransport`)을 실은 클라이언트로 부른다.
가짜 전송은 모든 요청을 계약(`tests/contracts/downstream/*.json`)에 대어 본다.

- 계약에 없는 메서드·경로로 보내면 실패한다 — 상대 레포가 검증하지 않는 호출이 생기지 않게.
- 필수 헤더가 빠지거나, 계약 예에 없는 본문·쿼리 칸을 보내면 실패한다.
- 응답은 계약의 응답 예를 그대로 돌려주고, 함수가 그것을 받아들여 뜻있는 값을 내는지 본다.

계약의 엔드포인트마다 아래 `DRIVERS` 에 하나씩 있다. 계약에 엔드포인트를 더하면 여기도 더해야
`test_every_contract_endpoint_has_a_driver` 가 통과한다.
"""

from __future__ import annotations

import hashlib
import json
import re
import uuid
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import parse_qsl

import httpx
import pytest

from app.config import get_settings
from app.services.character import chat_svc
from app.services.character import chat_svc_control as control
from app.services.character import chat_svc_events as events
from app.services.character import chat_svc_lifecycle as lifecycle
from app.services.character import chat_svc_recovery as recovery
from app.services.character.chat_svc_batch import GenerationReference
from app.services.character.chat_svc_http import ChatSvcClients, ChatSvcRest
from app.services.chat_stream.types import GenerationExecutionMode
from app.services.chat_stream.upstream import ChatSvcUpstream
from app.services.conversation import call_aside, reply_suggestions
from app.services.conversation_voice.voice_assets import VoiceDeliveryClient, VoicePart

HERE = Path(__file__).resolve().parent / "downstream"
CHAT_BASE = "http://chat-svc.test"
VOICE_BASE = "http://voice-svc.test"
MEMBER = 7


def _contract(service: str) -> dict:
    return json.loads((HERE / f"{service}.json").read_bytes().replace(b"\r\n", b"\n"))


CONTRACTS = {"chat-svc": _contract("chat-svc"), "voice-svc": _contract("voice-svc")}
ENDPOINTS = {
    endpoint["id"]: (service, endpoint)
    for service, doc in CONTRACTS.items()
    for endpoint in doc["endpoints"]
}
CHAT = {i: e for i, (s, e) in ENDPOINTS.items() if s == "chat-svc"}
RUN = CHAT["run.read"]["response"]["runId"]
CHAR = CHAT["run.read"]["response"]["characterUid"]
CH1 = CHAT["run.read"]["response"]["chapterUid"]


def _pattern(path: str) -> re.Pattern:
    parts = re.split(r"(\{[^}]+\})", path)
    return re.compile(
        "^" + "".join("[^/]+" if p.startswith("{") else re.escape(p) for p in parts) + "$"
    )


def _covered_by(sent: object, example: object) -> list[str]:
    """보낸 본문의 칸이 모두 계약 예에 있는가. 목록은 원소마다 예의 첫 원소에 댄다."""
    if isinstance(sent, dict):
        if not isinstance(example, dict):
            return ["<object>"]
        missing = [key for key in sent if key not in example]
        for key in sent:
            if key in example:
                missing += [f"{key}.{m}" for m in _covered_by(sent[key], example[key])]
        return missing
    if isinstance(sent, list) and isinstance(example, list) and example:
        return [m for item in sent for m in _covered_by(item, example[0])]
    return []


class Downstream:
    """계약에 대어 보는 가짜 하위 서비스. 응답은 계약 예이고 테스트가 바꿀 수 있다."""

    def __init__(self, service: str, base: str) -> None:
        self.service = service
        self.base = base
        self.seen: list[str] = []
        # 어긋남은 여기 모은다. api-svc 함수가 넓은 except 로 전송 예외를 삼켜도 끝에서 드러난다.
        self.violations: list[str] = []
        self.overrides: dict[str, tuple[int, object]] = {}

    def respond(self, endpoint_id: str, status: int, body: object = None) -> None:
        self.overrides[endpoint_id] = (status, body)

    def _match(self, request: httpx.Request) -> dict:
        path = request.url.path
        for endpoint in CONTRACTS[self.service]["endpoints"]:
            if endpoint["method"] == request.method and _pattern(endpoint["path"]).match(path):
                return endpoint
        raise AssertionError(f"계약에 없는 호출: {self.service} {request.method} {path}")

    def handler(self, request: httpx.Request) -> httpx.Response:
        try:
            return self._handle(request)
        except AssertionError as exc:
            self.violations.append(str(exc))
            raise

    def _handle(self, request: httpx.Request) -> httpx.Response:
        assert str(request.url).startswith(self.base)
        endpoint = self._match(request)
        missing_headers = [h for h in endpoint["headers"]["required"] if h not in request.headers]
        assert not missing_headers, (endpoint["id"], missing_headers)
        query = dict(parse_qsl(request.url.query.decode()))
        allowed_query = endpoint["query"] or {}
        assert set(query) <= set(allowed_query), (endpoint["id"], set(query) - set(allowed_query))
        if request.content:
            body = json.loads(request.content)
            extra = _covered_by(body, endpoint["request"])
            assert not extra, f"{endpoint['id']}: 계약 예에 없는 칸을 보낸다 {extra}"
        else:
            assert endpoint["method"] == "GET" or endpoint["request"] == {}, endpoint["id"]
        self.seen.append(endpoint["id"])
        status, body = self.overrides.get(
            endpoint["id"], (endpoint["statuses"][0], endpoint["response"])
        )
        if endpoint["kind"] == "sse":
            return httpx.Response(status, headers={"content-type": "text/event-stream"}, content=b"")
        if endpoint["kind"] == "bytes":
            return httpx.Response(status, content=b"RIFF" if status == 200 else b"{}")
        return httpx.Response(status, json=body)

    def client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(transport=httpx.MockTransport(self.handler))


@pytest.fixture
def settings():
    return get_settings().model_copy(update={
        "chat_svc_base_url": CHAT_BASE,
        "chat_svc_internal_token": "internal-token",
        "voice_service_url": VOICE_BASE,
        "voice_service_token": "voice-token",
    })


@pytest.fixture
async def chat_down(settings):
    down = Downstream("chat-svc", CHAT_BASE)
    async with down.client() as client:
        rest = ChatSvcRest(client, settings)
        down.chat = ChatSvcClients(lookup=rest, turn=rest, aside=rest, recovery=rest)
        down.http = client
        down.settings = settings
        yield down


@pytest.fixture
async def voice_down(settings):
    down = Downstream("voice-svc", VOICE_BASE)
    async with down.client() as client:
        down.voice = VoiceDeliveryClient(client, settings)
        yield down


def _signed(data: dict) -> dict:
    digest = hashlib.sha256(events.canonical_json(data).encode("utf-8")).hexdigest()
    return {**data, "digest": digest}


def _generation_event() -> events.RunEventV1:
    ref = dict(ownerId=str(MEMBER), runId=RUN, jobId="job-1", attempt=1, terminalEventId="42")
    return events.RunEventV1.parse(_signed(dict(
        eventId="generation:42", eventKind="GENERATION_TERMINAL", schemaVersion=1,
        ownerId=str(MEMBER), runId=RUN, characterUid=CHAR, chapterUid=CH1, stateVersion=1,
        committedAt="2026-11-05T00:00:00Z", jobId="job-1", attempt=1, turnNo=1,
        terminalEventId="42", outcome="READY", segmentCount=1, canonicalResultRef=ref,
    )))


ACK = CHAT["lifecycleCompletions.ack"]["request"]["acks"][0]
EVENT_REF = {k: v for k, v in CHAT["runEvents.release"]["request"].items() if k != "retryAfterSeconds"}


# ── chat-svc ─────────────────────────────────────────────────────────


async def drive_catalog_character(down, monkeypatch):
    assert await chat_svc.content_locales(down.chat, uuid.UUID(CHAR), member_id=MEMBER) == ["en", "ja", "ko"]


async def drive_journey_read(down, monkeypatch):
    assert await chat_svc.active_run(down.chat, MEMBER, uuid.UUID(CHAR)) == RUN


async def drive_session_open(down, monkeypatch):
    journey = CHAT["journey.read"]["response"]
    down.respond("journey.read", 200, {
        **journey, "chapters": [{**journey["chapters"][0], "activeRunId": None}],
    })
    down.respond("session.open", 201, CHAT["session.open"]["response"])

    async def next_chapter(member_id, character_id):
        return SimpleNamespace(stage_uid=CH1, carryover_from_run_id="run_previous")

    async def fixed(value):
        return value

    monkeypatch.setattr(chat_svc, "_next_chapter", next_chapter)
    monkeypatch.setattr(chat_svc, "_content_locale_for", lambda member_id: fixed("ko"))
    monkeypatch.setattr(chat_svc, "_voice_id_for", lambda character_id, *, language: fixed(
        CHAT["session.open"]["request"]["voiceId"]))
    monkeypatch.setattr(chat_svc, "_display_name_for", lambda member_id: fixed("민수"))
    monkeypatch.setattr(chat_svc, "_register_run", lambda *args: fixed(True))
    assert await chat_svc._open_run(down.chat, MEMBER, 1, uuid.UUID(CHAR), prefix="contract") == RUN


async def drive_run_read(down, monkeypatch):
    liveness = await chat_svc.run_liveness(down.chat, MEMBER, RUN)
    assert (liveness.state, liveness.turns_used, liveness.turns_remaining, liveness.turn_limit) == (
        "usable", 0, 10, 10)
    down.respond("run.read", 404, CHAT["run.read"].get("errorExample") or {
        "detail": {"error": {"code": CHAT["run.read"]["errorCodes"][0]}}})
    assert await chat_svc.run_is_gone(down.chat, MEMBER, RUN) is True


async def drive_run_finalize(down, monkeypatch):
    settlement = await chat_svc.finalize_run(down.chat, MEMBER, RUN)
    assert settlement is not None and settlement.passed and settlement.affinity_score == 62
    assert settlement.reason_codes == ("TARGET_REACHED",)


async def drive_run_abandon(down, monkeypatch):
    assert await chat_svc.close_run_on_exit(down.chat, MEMBER, RUN) is True
    assert down.seen[-1] == "run.abandon"


async def drive_run_end(down, monkeypatch):
    run = CHAT["run.read"]["response"]
    down.respond("run.read", 200, {**run, "chapter": {**run["chapter"], "turnLimit": None},
                                   "turn": {**run["turn"], "remaining": None}})
    assert await chat_svc.close_run_on_exit(down.chat, MEMBER, RUN) is True
    assert down.seen[-1] == "run.end"


async def drive_run_locale(down, monkeypatch):
    async def fixed(value):
        return value

    monkeypatch.setattr(chat_svc, "_content_locale_for", lambda member_id: fixed("en"))
    monkeypatch.setattr(chat_svc, "_voice_id_for", lambda character_id, *, language: fixed(
        CHAT["run.locale"]["request"]["voiceId"]))
    monkeypatch.setattr(chat_svc, "_record_session_locale", lambda run_id, **kw: fixed(None))
    switched = await chat_svc._align_run_locale(down.chat, MEMBER, 1, RUN, run_locale="ko")
    assert switched == ("en", CHAT["run.locale"]["request"]["voiceId"])


async def drive_run_generation(down, monkeypatch):
    status, body = await chat_svc.generation_result(down.chat, MEMBER, RUN, "m-1")
    assert status == 200 and body["generationJobId"] == "job-1"


async def drive_generation_batch_get(down, monkeypatch):
    reference = GenerationReference(
        run_id=RUN, client_message_id="m-1", generation_job_id="job-1", attempt=1,
        terminal_event_id=42, execution_mode=GenerationExecutionMode("inline"),
    )
    results = await chat_svc.batch_generation_results(down.chat, (reference,), member_id=MEMBER, timeout=3.0)
    assert len(results) == 1 and results[0].body["status"] == "ready"


async def _suggestions(down, method):
    turn = SimpleNamespace(chat_svc_run_id=RUN)
    budget = SimpleNamespace(remaining=lambda: 3.0)
    response = await reply_suggestions._forward(
        down.chat, turn, member_id=MEMBER, method=method, based_on_turn_no=1, budget=budget
    )
    parsed = reply_suggestions._parse_upstream(response.json(), run_id=RUN, based_on_turn_no=1)
    assert parsed.status == "generating"


async def drive_reply_suggestions_create(down, monkeypatch):
    await _suggestions(down, "POST")


async def drive_reply_suggestions_read(down, monkeypatch):
    await _suggestions(down, "GET")


async def drive_run_aside(down, monkeypatch):
    trigger = CHAT["run.aside"]["request"]["observation"]["items"][0]
    dialogue = await call_aside._generate(
        down.chat, member_id=MEMBER, run_id=RUN, trigger=trigger, tts_client_id="tts-client-1"
    )
    assert dialogue == CHAT["run.aside"]["response"]["dialogue"]


async def drive_run_lifecycle(down, monkeypatch):
    down.respond("run.lifecycle", 202, CHAT["run.lifecycle"]["response"])
    accepted = await lifecycle.send_command(down.chat, MEMBER, RUN, dict(CHAT["run.lifecycle"]["request"]))
    assert accepted.state == "PENDING" and accepted.completion is None


async def drive_run_lifecycle_status(down, monkeypatch):
    status = await lifecycle.read_status(down.chat, MEMBER, RUN)
    assert (status.usedTurns, status.remainingTurns) == (3, 7)


async def drive_run_control(down, monkeypatch):
    result = await control.read_control(down.chat, MEMBER, RUN, character_uid=CHAR, chapter_uid=CH1)
    assert result.admits_generation


async def drive_completions_claim(down, monkeypatch):
    assert await lifecycle.claim_completions(down.chat) == ()


async def drive_completions_ack(down, monkeypatch):
    assert await lifecycle.acknowledge_references(down.chat, (ACK,)) == ("op-1",)


async def drive_completions_release(down, monkeypatch):
    assert await lifecycle.release_references(down.chat, (ACK,)) == ("op-1",)


async def drive_run_events_claim(down, monkeypatch):
    assert await events.claim_events(down.chat) == []


async def drive_run_events_ack(down, monkeypatch):
    assert await events.ack_event(down.chat, EVENT_REF) is True


async def drive_run_events_ack_batch(down, monkeypatch):
    assert await events.ack_events(down.chat, [EVENT_REF]) == ("1",)


async def drive_run_events_release(down, monkeypatch):
    assert await events.release_event(down.chat, EVENT_REF, retry_after_seconds=5) is True


async def drive_run_events_resolve(down, monkeypatch):
    manifests = await events.resolve_events(down.chat, [_generation_event()])
    assert manifests[0]["clientMessageId"] == "m-1"


async def drive_generations_recover(down, monkeypatch):
    reference = CHAT["generations.recover"]["request"]["references"][0]
    assert await recovery.recover_generations(down.chat, [reference]) == [(None, "GENERATION_NOT_FOUND")]


async def drive_generations_fence(down, monkeypatch):
    status, body = await recovery.fence_generation(
        down.chat, MEMBER, RUN, "m-1", target_attempt=1, operation_kind="message",
        user_message_fingerprint="a" * 64,
    )
    assert status == 200 and body["generationJobId"] == "job-1"


async def _stream(down, open_):
    managed = await open_(ChatSvcUpstream(down.http, down.settings))
    try:
        assert managed.response.status_code == 200
    finally:
        await managed.aclose()


async def drive_messages_stream(down, monkeypatch):
    request = CHAT["run.messages.stream"]["request"]
    await _stream(down, lambda up: up.open_message(
        member_id=MEMBER, run_id=RUN, user_message=request["userMessage"], client_message_id="m-1",
        tts_client_id="tts-client-1", target_attempt=1, observation=request["observation"],
    ))


async def drive_opening_stream(down, monkeypatch):
    await _stream(down, lambda up: up.open_opening(
        member_id=MEMBER, run_id=RUN, client_message_id="m-0", tts_client_id="tts-client-1",
        target_attempt=1,
    ))


async def drive_events(down, monkeypatch):
    await _stream(down, lambda up: up.open_events(member_id=MEMBER, run_id=RUN, last_event_id=3))


# ── voice-svc ────────────────────────────────────────────────────────


async def drive_deliveries_list(down, monkeypatch):
    lookup = await down.voice.lookup(run_id=RUN, turn_ref="3", seq=0)
    assert lookup.parts == (VoicePart(seq=0, asset_id="asset-2"),) and not lookup.pending


async def drive_voices_list(down, monkeypatch):
    from app.api.routes.admin_voices import _item

    voices = await down.voice.list_voices()
    item = _item(voices[0])
    assert (item.language, item.version, item.provider_title) == ("ko", 1, "서연-평소")


async def drive_asset_content(down, monkeypatch):
    assert await down.voice.read_asset("asset-2") == b"RIFF"
    down.respond("tts.asset.content", 409)
    assert await down.voice.read_asset("asset-2") is None


DRIVERS = {
    "catalog.character": drive_catalog_character,
    "journey.read": drive_journey_read,
    "session.open": drive_session_open,
    "run.read": drive_run_read,
    "run.finalize": drive_run_finalize,
    "run.abandon": drive_run_abandon,
    "run.end": drive_run_end,
    "run.locale": drive_run_locale,
    "run.generation": drive_run_generation,
    "generation.batchGet": drive_generation_batch_get,
    "run.replySuggestions.create": drive_reply_suggestions_create,
    "run.replySuggestions.read": drive_reply_suggestions_read,
    "run.aside": drive_run_aside,
    "run.lifecycle": drive_run_lifecycle,
    "run.lifecycleStatus": drive_run_lifecycle_status,
    "run.control": drive_run_control,
    "lifecycleCompletions.claim": drive_completions_claim,
    "lifecycleCompletions.ack": drive_completions_ack,
    "lifecycleCompletions.release": drive_completions_release,
    "runEvents.claim": drive_run_events_claim,
    "runEvents.ack": drive_run_events_ack,
    "runEvents.ackBatch": drive_run_events_ack_batch,
    "runEvents.release": drive_run_events_release,
    "runEvents.resolve": drive_run_events_resolve,
    "generations.recover": drive_generations_recover,
    "generations.fence": drive_generations_fence,
    "run.messages.stream": drive_messages_stream,
    "run.opening.stream": drive_opening_stream,
    "run.events": drive_events,
    "tts.deliveries.list": drive_deliveries_list,
    "voices.list": drive_voices_list,
    "tts.asset.content": drive_asset_content,
}


def test_every_contract_endpoint_has_a_driver() -> None:
    assert set(DRIVERS) == set(ENDPOINTS)


@pytest.mark.parametrize("endpoint_id", sorted(DRIVERS))
async def test_client_follows_the_contract(endpoint_id, chat_down, voice_down, monkeypatch) -> None:
    service, _ = ENDPOINTS[endpoint_id]
    down = chat_down if service == "chat-svc" else voice_down
    try:
        await DRIVERS[endpoint_id](down, monkeypatch)
    finally:
        assert not down.violations, down.violations
    assert endpoint_id in down.seen, f"{endpoint_id}: 함수가 이 엔드포인트를 부르지 않았다"
