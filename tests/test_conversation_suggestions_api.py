from types import ModuleType, SimpleNamespace
import sys

import httpx
import pytest
from fastapi import FastAPI, HTTPException
from app.services.observability.error_code import install_error_handlers

from app.api.routes import conversation_suggestions as routes
from app.api.routes.conversation_stream import get_stream_member_id
from app.db.session import get_db
from tests.chat_clients import stub_clients

PATH = "/api/v1/conversations/character/turns/turn/reply-suggestions"
MAX_ACTIVE = 32


@pytest.fixture
async def client(monkeypatch):
    app = FastAPI()
    install_error_handlers(app)
    app.include_router(routes.router)
    app.state.clients = stub_clients()
    app.dependency_overrides[get_db] = lambda: None
    app.dependency_overrides[get_stream_member_id] = lambda: 7
    monkeypatch.setattr(
        routes,
        "get_settings",
        lambda: SimpleNamespace(
            chat_reply_suggestions_enabled=False,
            chat_reply_suggestions_max_active=MAX_ACTIVE,
        ),
    )

    async def allow_character(*args, **kwargs):
        return None

    monkeypatch.setattr(routes, "require_character_ref", allow_character)
    calls = []

    async def suggestions_for_turn(chat, db, **kwargs):
        calls.append(kwargs)
        return (202 if kwargs["method"] == "POST" else 200), {"status": "generating"}

    module = ModuleType("app.services.conversation.reply_suggestions")
    module.suggestions_for_turn = suggestions_for_turn
    monkeypatch.setitem(sys.modules, module.__name__, module)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as http:
        yield http, calls, app


async def test_strict_empty_body_and_no_client_run_binding(client):
    http, calls, _ = client
    for body in ({"runId": "r"}, {"basedOnTurnNo": 0}, [], None, True):
        response = await http.post(PATH, json=body)
        assert response.status_code == 422
        assert response.headers["cache-control"] == "no-store"
    assert calls == []
    response = await http.post(PATH, json={})
    assert response.status_code == 202
    assert response.headers["cache-control"] == "no-store"
    assert calls == [
        dict(
            member_id=7,
            character_ref="character",
            turn_id="turn",
            method="POST",
            enabled=False,
        )
    ]
    assert (await http.get(PATH)).status_code == 200
    assert (await http.get(PATH + "?runId=bad")).status_code == 422


async def test_auth_and_service_errors_are_never_cached(client):
    http, calls, app = client

    def denied():
        raise HTTPException(401, "login required")

    app.dependency_overrides[get_stream_member_id] = denied
    response = await http.post(PATH, json={})
    assert response.status_code == 401
    assert response.headers["cache-control"] == "no-store"
    assert calls == []


async def test_capacity_rejects_without_upstream(client, monkeypatch):
    http, calls, _ = client
    monkeypatch.setattr(routes, "_active", MAX_ACTIVE)
    response = await http.post(PATH, json={})
    assert response.status_code == 503
    assert calls == []
