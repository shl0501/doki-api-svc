import asyncio
import json
import logging
from uuid import UUID

import httpx
import pytest

from app.config import Settings
from app.services.character import chat_svc
from app.services.character.chat_svc_http import ChatSvcRest


async def _noop_settle(member_id, character_id):
    return None


@pytest.mark.asyncio
async def test_display_name_falls_back_to_none_when_nickname_is_blank(monkeypatch):
    """닉네임이 비어 있으면 이름을 안 보낸다.

    빈 문자열을 보내면 chat-svc 가 그것을 이름으로 받아 캐릭터가 아무도 아닌 사람을
    부르게 된다. 없으면 없다고 말해야 저쪽이 자기 기본 이름으로 떨어진다 — 가입 직후
    프로필을 아직 안 받은 회원이 여기 걸린다.
    """
    for blank in (None, "", "   "):
        class _Result:
            @staticmethod
            def one_or_none():
                return blank, "active"

        class _Session:
            async def __aenter__(self):
                return self

            async def __aexit__(self, *exc):
                return False

            @staticmethod
            async def execute(*args, **kwargs):
                return _Result()

        monkeypatch.setattr(
            "app.db.session.AsyncSessionLocal", lambda: _Session(), raising=False
        )
        assert await chat_svc._display_name_for(1) is None


# ─────────────────── 전송 주입 기반 함수 테스트 ───────────────────
#
# `set_transport` 로 MockTransport 를 꽂아 공개 함수의 응답 해석을 실제 HTTP
# 왕복(가짜 전송) 위에서 고정한다 — 리팩터링 전에는 이 계층에 테스트가 없었다.


def _injected(handler) -> tuple[httpx.AsyncClient, ChatSvcRest]:
    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    settings = Settings(
        _env_file=None,
        chat_svc_base_url="http://chat-svc.test",
        chat_svc_internal_token="internal-token",
    )
    return client, ChatSvcRest(client, settings)


_UID = UUID("abcdefab-cdef-4abc-8def-abcdefabcdef")


def _settled_body(settlement: dict, *, chapter_status: str = "COMPLETED") -> dict:
    return {
        "runId": "run-1",
        "chapterUid": str(_UID),
        "chapter": {"status": chapter_status},
        "settlement": settlement,
    }


async def test_finalize_run_maps_settlement_fields():
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/v1/runs/run-1/finalize"
        assert request.method == "POST"
        return httpx.Response(
            200,
            json={
                "runId": "run-1", "chapterUid": str(_UID),
                "chapter": {"status": "COMPLETED"},
                "settlement": {"outcome": "PASS", "reasonCodes": ["MISSION_DONE"]},
                # 은퇴한 4축. 남아 있어도 공략도로 읽지 않는다.
                "relationship": {"axes": {"trust": 3}},
                # 우리가 읽지 않는 키. 와도 무시된다.
                "unlockedChapterUid": str(_UID),
            },
        )

    client, rest = _injected(handler)
    chat_svc.set_transport(rest)
    try:
        settled = await chat_svc.finalize_run(1, "run-1")
        assert settled is not None
        assert settled.passed is True
        # 4축은 080 에서 은퇴했다. 본문에 남아 있어도 점수로 해석하지 않는다.
        assert settled.affinity_score is None and settled.affinity_target is None
        assert settled.reason_codes == ("MISSION_DONE",)
        assert not hasattr(settled, "next_stage_uid")
        assert settled.dialogue is None
    finally:
        chat_svc.set_transport(None)
        await client.aclose()


async def test_finalize_run_reads_the_chapter_affinity():
    body = _settled_body(
        {
            "outcome": "PASS",
            "reasonCodes": ["MISSION_DONE"],
            "affinityScore": 42,
            "affinityTarget": 60,
        }
    )
    client, rest = _injected(lambda request: httpx.Response(200, json=body))
    chat_svc.set_transport(rest)
    try:
        settled = await chat_svc.finalize_run(1, "run-1")
        assert settled is not None
        assert settled.affinity_score == 42 and settled.affinity_target == 60
    finally:
        chat_svc.set_transport(None)
        await client.aclose()


async def test_finalize_run_tolerates_a_settlement_that_predates_affinity():
    """축이 은퇴하기 전 모양의 정산에도 점수는 None 으로 통과한다."""
    body = _settled_body({"outcome": "PASS", "reasonCodes": ["MISSION_DONE"]})
    client, rest = _injected(lambda request: httpx.Response(200, json=body))
    chat_svc.set_transport(rest)
    try:
        settled = await chat_svc.finalize_run(1, "run-1")
        assert settled is not None
        assert settled.affinity_score is None and settled.affinity_target is None
    finally:
        chat_svc.set_transport(None)
        await client.aclose()


@pytest.mark.parametrize(
    "affinity",
    [
        {"affinityScore": "42"},
        {"affinityScore": 1.5},
        {"affinityScore": -1},
        # bool 은 int 의 하위형이라 따로 막는다 — True 가 점수 1 로 원장에 들어가면 안 된다.
        {"affinityScore": True},
        {"affinityTarget": "60"},
        {"affinityTarget": -1},
        {"affinityTarget": True},
    ],
)
async def test_finalize_rejects_a_malformed_affinity(affinity):
    """잘못된 점수를 원장에 쓰느니 정산을 거부한다."""
    body = _settled_body(
        {"outcome": "PASS", "reasonCodes": ["MISSION_DONE"], **affinity}
    )
    client, rest = _injected(lambda request: httpx.Response(200, json=body))
    chat_svc.set_transport(rest)
    try:
        assert await chat_svc.finalize_run(1, "run-1") is None
    finally:
        chat_svc.set_transport(None)
        await client.aclose()


@pytest.mark.parametrize("chapter", [
    None, {}, [], {"status": "ACTIVE"}, {"status": "RESOLVING"},
    {"status": "ABANDONED"}, {"status": True},
])
async def test_finalize_settlement_requires_confirmed_completed_chapter(chapter):
    """A typed settlement authorizes closed-reference cleanup, so require closure."""
    body = {
        "runId": "run-1", "chapterUid": str(_UID),
        "settlement": {"outcome": "PASS", "reasonCodes": ["MISSION_DONE"]},
    }
    if chapter is not None:
        body["chapter"] = chapter
    client, rest = _injected(lambda request: httpx.Response(200, json=body))
    chat_svc.set_transport(rest)
    try:
        assert await chat_svc.finalize_run(1, "run-1") is None
    finally:
        chat_svc.set_transport(None)
        await client.aclose()


async def test_close_run_on_exit_abandons_a_gated_chapter():
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if request.method == "GET":
            return httpx.Response(
                200,
                json={"chapter": {"status": "ACTIVE", "turnLimit": 10}},
            )
        assert request.url.path == "/v1/runs/run-1/abandon"
        return httpx.Response(200, json={"chapter": {"status": "ABANDONED"}})

    client, rest = _injected(handler)
    chat_svc.set_transport(rest)
    try:
        assert await chat_svc.close_run_on_exit(1, "run-1") is True
        assert [(request.method, request.url.path) for request in requests] == [
            ("GET", "/v1/runs/run-1"),
            ("POST", "/v1/runs/run-1/abandon"),
        ]
    finally:
        chat_svc.set_transport(None)
        await client.aclose()


async def test_close_run_on_exit_ends_free_chat():
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if request.method == "GET":
            return httpx.Response(
                200,
                json={"chapter": {"status": "ACTIVE", "turnLimit": None}},
            )
        assert request.url.path == "/v1/runs/run-1/end"
        assert len(json.loads(request.content)["clientActionId"]) == 32
        return httpx.Response(200, json={"chapter": {"status": "COMPLETED"}})

    client, rest = _injected(handler)
    chat_svc.set_transport(rest)
    try:
        assert await chat_svc.close_run_on_exit(1, "run-1") is True
        assert [(request.method, request.url.path) for request in requests] == [
            ("GET", "/v1/runs/run-1"),
            ("POST", "/v1/runs/run-1/end"),
        ]
    finally:
        chat_svc.set_transport(None)
        await client.aclose()


async def test_send_turn_returns_only_new_lines():
    polls = {"count": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "POST":
            assert request.url.path == "/v1/runs/run-1/messages"
            return httpx.Response(202)
        polls["count"] += 1
        # 첫 조회(보내기 전)는 직전 턴의 대사 1개, 이후 조회는 새 대사가 붙는다.
        messages = [{"role": "character", "turnNo": 1, "text": "이전 대사"}]
        if polls["count"] > 1:
            messages.append({"role": "character", "turnNo": 2, "text": "새 대사"})
        return httpx.Response(
            200,
            json={
                "chapter": {"status": "ACTIVE"},
                "turn": {"remaining": 5},
                "messages": messages,
            },
        )

    client, rest = _injected(handler)
    chat_svc.set_transport(rest)
    try:
        assert await chat_svc.send_turn(1, "run-1", "안녕") == ["새 대사"]
    finally:
        chat_svc.set_transport(None)
        await client.aclose()


@pytest.mark.parametrize("value", [42, 0])
async def test_free_chat_turn_count_reads_free_chat_card(value):
    """FREE_CHAT 카드의 turnCount 가 관계도 표시값이다.

    게이트 카드는 이 필드를 싣지 않는다 — 게이트가 몇 턴인지는 관계도가 아니라
    진행이므로, 필드가 실린 카드(FREE_CHAT)를 찾아 읽는다. 0도 값이다. 첫 통화
    전에는 0이 화면에 그대로 보여야 하므로, 0을 값 없음으로 흘리면 안 된다.
    """

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.method == "GET"
        assert request.url.path == f"/v1/me/characters/{_UID}/journey"
        assert request.headers["X-User-Id"] == "1"
        return httpx.Response(
            200,
            json={
                "chapters": [
                    # 게이트 카드 — turnCount 를 싣지 않는다. 건너뛴다.
                    {"chapterUid": str(_UID), "status": "CLEARED", "activeRunId": None},
                    {
                        "chapterUid": str(_UID),
                        "status": "AVAILABLE",
                        "activeRunId": None,
                        "turnCount": value,
                    },
                ]
            },
        )

    client, rest = _injected(handler)
    chat_svc.set_transport(rest)
    try:
        assert await chat_svc.free_chat_turn_count(1, _UID) == value
    finally:
        chat_svc.set_transport(None)
        await client.aclose()


async def test_free_chat_turn_count_returns_none_when_journey_unreadable():
    """journey 읽기에 실패하면 None — 표시가 화면을 깨면 안 된다."""

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(503)

    client, rest = _injected(handler)
    chat_svc.set_transport(rest)
    try:
        assert await chat_svc.free_chat_turn_count(1, _UID) is None
    finally:
        chat_svc.set_transport(None)
        await client.aclose()


async def test_is_usable_branches():
    responses: dict[str, httpx.Response] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        res = responses["next"]
        if isinstance(res, Exception):
            raise res
        return res

    client, rest = _injected(handler)
    chat_svc.set_transport(rest)
    try:
        # 전송 실패는 미확정이므로 새 생성을 접수하지 않는다.
        responses["next"] = httpx.ConnectError("boom")
        assert await chat_svc._is_usable(1, "run-1") is None
        # 조회는 됐는데 run 을 못 읽는다 → 못 쓴다.
        responses["next"] = httpx.Response(404)
        assert await chat_svc._is_usable(1, "run-1") is False
        # ACTIVE 이고 턴이 남아 있다 → 쓴다.
        responses["next"] = httpx.Response(
            200, json={"chapter": {"status": "ACTIVE", "turnLimit": 10}, "turn": {"remaining": 3}}
        )
        assert await chat_svc._is_usable(1, "run-1") is True
        # 챕터가 닫혔다 → 못 쓴다.
        responses["next"] = httpx.Response(
            200, json={"chapter": {"status": "RESOLVING", "turnLimit": 10}, "turn": {"remaining": 0}}
        )
        assert await chat_svc._is_usable(1, "run-1") is False
    finally:
        chat_svc.set_transport(None)
        await client.aclose()


@pytest.mark.parametrize(
    "response,gone",
    [
        pytest.param(
            httpx.Response(404, json={"detail": {"error": {
                "code": "RUN_NOT_FOUND", "retryable": False, "runId": "run-1",
            }}}), True, id="confirmed-run-not-found",
        ),
        pytest.param(httpx.Response(404, json={"detail": "Not Found"}), False, id="router-404"),
        pytest.param(httpx.Response(404, text="<html>Not Found</html>"), False, id="proxy-404"),
        pytest.param(httpx.Response(404), False, id="empty-404"),
        pytest.param(httpx.Response(404, json=[]), False, id="non-object"),
        pytest.param(httpx.Response(404, json={"detail": []}), False, id="bad-detail"),
        pytest.param(httpx.Response(404, json={"detail": {"error": []}}), False, id="bad-error"),
        pytest.param(httpx.Response(404, json={"detail": {"code": "RUN_NOT_FOUND"}}), False, id="wrong-envelope"),
        pytest.param(httpx.Response(404, json={"detail": {"error": {"code": "CANONICAL_RESULTS_UNAVAILABLE"}}}), False, id="other-error"),
        pytest.param(httpx.Response(503, json={"detail": {"error": {"code": "RUN_NOT_FOUND"}}}), False, id="wrong-status"),
        pytest.param(httpx.ReadTimeout("run lookup timed out"), False, id="timeout"),
    ],
)
@pytest.mark.parametrize("reader", ["run_is_gone", "run_liveness"])
async def test_run_not_found_requires_exact_http_envelope(response, gone, reader, monkeypatch):
    def handler(request):
        assert (request.method, request.url.path) == ("GET", "/v1/runs/run-1")
        if isinstance(response, Exception):
            raise response
        return response

    client, rest = _injected(handler)
    monkeypatch.setattr(chat_svc, "_rest", lambda: rest)
    try:
        result = await getattr(chat_svc, reader)(1, "run-1")
        if reader == "run_is_gone":
            assert result is gone
        else:
            assert result.state == ("terminal" if gone else "unknown")
    finally:
        await client.aclose()


async def test_open_recovery_get_failure_queues_check_without_forcing_judgment(
    db_session_factory, monkeypatch
):
    from app.models import ChatRunFinalization
    from tests.services.test_call_finalization import seed

    async with db_session_factory() as db:
        _, identity, _ = await seed(db)
        await db.commit()

    def handler(request):
        if request.url.path == "/v1/runs/run-A":
            return httpx.Response(200, json={})
        return httpx.Response(200, json={"chapters": [{"activeRunId": "run-A"}]})

    async def pending(*args):
        return False

    monkeypatch.setattr("app.db.session.AsyncSessionLocal", db_session_factory)
    monkeypatch.setattr(chat_svc, "await_finalize", pending)
    client, rest = _injected(handler)
    chat_svc.set_transport(rest)
    try:
        assert (
            await chat_svc._open_run(
                identity.member_id, identity.character_id, _UID, prefix="test"
            )
            is None
        )
        async with db_session_factory() as db:
            job = await db.get(ChatRunFinalization, identity.run_id)
            assert job.state == "pending" and not job.force_finalize
    finally:
        chat_svc.set_transport(None)
        await client.aclose()


# ─────────────────── run 생존 판정(이어하기) ───────────────────


def test_liveness_of_pure_branches():
    """스냅샷 하나로 usable/awaiting_finalize/terminal/unknown 을 가른다."""
    assert chat_svc.liveness_of(None).state == "unknown"
    active = chat_svc.liveness_of(
        {"chapter": {"status": "ACTIVE", "turnLimit": 10}, "turn": {"used": 3, "remaining": 7}}
    )
    assert active.state == "usable"
    assert (active.turns_used, active.turns_remaining, active.turn_limit) == (3, 7, 10)
    assert active.run_status == "ACTIVE"
    # 턴을 다 썼으면 발화는 못 받지만 판은 살아 있다 — 정산만 남았다.
    assert (
        chat_svc.liveness_of({"chapter": {"status": "ACTIVE"}, "turn": {"remaining": 0}}).state
        == "awaiting_finalize"
    )
    assert (
        chat_svc.liveness_of({"chapter": {"status": "RESOLVING"}, "turn": {"remaining": 0}}).state
        == "awaiting_finalize"
    )
    # FREE_CHAT 은 remaining 이 None 이다 — ACTIVE 면 계속 쓴다.
    assert (
        chat_svc.liveness_of(
            {"chapter": {"status": "ACTIVE", "turnLimit": None}, "turn": {"used": 12, "remaining": None}}
        ).state
        == "usable"
    )
    for closed in ("COMPLETED", "ABANDONED", "SOMETHING_NEW"):
        assert chat_svc.liveness_of({"chapter": {"status": closed}}).state == "terminal"
    # 상태 문자열이 없거나 모양이 깨진 200 은 '모른다'다 — terminal 로 읽으면 강제 정산이 난다.
    for broken in ({}, {"chapter": {"status": None}}, {"chapter": "ACTIVE"}, {"chapter": {"status": "ACTIVE"}, "turn": 3}):
        got = chat_svc.liveness_of(broken)
        assert got.state in ("unknown", "usable"), broken
    empty = chat_svc.liveness_of({})
    assert empty.state == "unknown"
    assert (empty.turns_used, empty.turns_remaining, empty.turn_limit, empty.run_status) == (
        None,
        None,
        None,
        None,
    )
    assert chat_svc.liveness_of({"chapter": {"status": "ACTIVE"}, "turn": 3}).state == "usable"


async def test_run_liveness_transport_branches():
    """404 만 terminal 이다. 전송 실패·5xx 는 '모른다'이지 판을 접을 근거가 아니다."""
    responses: dict[str, object] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        res = responses["next"]
        if isinstance(res, Exception):
            raise res
        return res

    client, rest = _injected(handler)
    chat_svc.set_transport(rest)
    try:
        responses["next"] = httpx.ConnectError("boom")
        assert (await chat_svc.run_liveness(1, "run-1")).state == "unknown"
        responses["next"] = httpx.Response(500)
        assert (await chat_svc.run_liveness(1, "run-1")).state == "unknown"
        responses["next"] = httpx.Response(
            404, json={"detail": {"error": {"code": "RUN_NOT_FOUND", "retryable": False}}}
        )
        gone = await chat_svc.run_liveness(1, "run-1")
        assert gone.state == "terminal" and gone.body is None
        body = {"chapter": {"status": "ACTIVE", "turnLimit": 10}, "turn": {"used": 1, "remaining": 9}}
        responses["next"] = httpx.Response(200, json=body)
        live = await chat_svc.run_liveness(1, "run-1")
        assert live == chat_svc.liveness_of(body) and live.body == body
    finally:
        chat_svc.set_transport(None)
        await client.aclose()
