"""실제 public route·소유권·upstream 변환을 함께 통과하는 계약 검사."""
from types import SimpleNamespace

import httpx
from fastapi import FastAPI

from app.api.routes import conversation_suggestions as routes
from app.api.routes.conversation_stream import get_stream_member_id
from app.db.session import get_db
from app.services.observability.error_code import install_error_handlers
from tests.test_conversation_suggestions_service import (
    _FakeRest, _generation_body, _internal_body, _ready_turn, _row_counts,
)
from tests.chat_clients import same_chat, stub_clients


async def test_public_route_binds_owned_turn_and_never_admits_a_conversation(db, monkeypatch):
    member, character, turn_id = await _ready_turn(db)
    before = await _row_counts(db)
    fake = _FakeRest(generation=(200, _generation_body()), internal=(200, _internal_body()))
    monkeypatch.setattr(routes, "get_settings", lambda: SimpleNamespace(
        chat_reply_suggestions_enabled=True, chat_reply_suggestions_max_active=32
    ))
    app = FastAPI()
    install_error_handlers(app)
    app.include_router(routes.router)
    app.state.clients = stub_clients(chat=same_chat(fake))
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[get_stream_member_id] = lambda: member.id
    path = f"/api/v1/conversations/{character.handle}/turns/{turn_id}/reply-suggestions"
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as http:
        response = await http.post(path, json={})
        assert response.status_code == 200
        body = response.json()
        assert body["turnId"] == turn_id
        assert body["runId"] == "run-1"
        assert body["basedOnTurnNo"] == 1
        assert len(body["suggestions"]) == 3
        assert response.headers["cache-control"] == "no-store"
        assert fake.calls[-1][2] == {"basedOnTurnNo": 1}
        assert (await http.get(path)).json() == body
        assert len(fake.calls) == 4
        app.dependency_overrides[get_stream_member_id] = lambda: member.id + 100
        forbidden = await http.get(path)
        assert forbidden.status_code == 404
        assert forbidden.headers["cache-control"] == "no-store"
        assert len(fake.calls) == 4
    assert await _row_counts(db) == before
