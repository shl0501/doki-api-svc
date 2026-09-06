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


async def test_finalize_run_maps_settlement_fields():
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/v1/runs/run-1/finalize"
        assert request.method == "POST"
        return httpx.Response(
            200,
            json={
                "settlement": {"outcome": "PASS", "reasonCodes": ["MISSION_DONE"]},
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
        assert settled.axes == {"trust": 3}
        assert settled.reason_codes == ("MISSION_DONE",)
        assert not hasattr(settled, "next_chapter_uid")
        assert settled.dialogue is None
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
        # 전송 실패 = 모른다 → 쓸 수 있다고 본다.
        responses["next"] = httpx.ConnectError("boom")
        assert await chat_svc._is_usable(1, "run-1") is True
        # 조회는 됐는데 run 을 못 읽는다 → 못 쓴다.
        responses["next"] = httpx.Response(404)
        assert await chat_svc._is_usable(1, "run-1") is False
        # ACTIVE 이고 턴이 남아 있다 → 쓴다.
        responses["next"] = httpx.Response(
            200, json={"chapter": {"status": "ACTIVE"}, "turn": {"remaining": 3}}
        )
        assert await chat_svc._is_usable(1, "run-1") is True
        # 챕터가 닫혔다 → 못 쓴다.
        responses["next"] = httpx.Response(
            200, json={"chapter": {"status": "RESOLVING"}, "turn": {"remaining": 0}}
        )
        assert await chat_svc._is_usable(1, "run-1") is False
    finally:
        chat_svc.set_transport(None)
        await client.aclose()


# ─────────────────── 배경 태스크 레지스트리 정리 ───────────────────


async def test_finished_finalize_task_is_reaped_from_registry(monkeypatch):
    async def quick(member_id, character_id, run_id, turn_no):
        return None

    monkeypatch.setattr(chat_svc, "_finalize_exhausted", quick)
    chat_svc.schedule_finalize(1, 2, "run-1")
    task = chat_svc._finalizes[(1, 2)]
    await task
    # done 콜백은 루프 한 바퀴 뒤에 돈다.
    await asyncio.sleep(0)
    assert (1, 2) not in chat_svc._finalizes


async def test_failed_reset_task_is_logged_and_reaped(monkeypatch, caplog):
    async def boom(member_id, ledger_character_id, character_uid):
        raise RuntimeError("boom")

    monkeypatch.setattr(chat_svc, "_close_active_run", boom)
    with caplog.at_level(logging.ERROR, logger="app.services.character.chat_svc"):
        chat_svc.reset_for_new_call(1, 2, _UID)
        task = chat_svc._resets[(1, _UID)]
        await asyncio.gather(task, return_exceptions=True)
        await asyncio.sleep(0)

    assert (1, _UID) not in chat_svc._resets
    assert any("chat_svc.reset_failed" in r.getMessage() for r in caplog.records)
