"""토큰 없는 요청의 dev 멤버 폴백(`app.api.deps.get_member_id_allow_dev`).

운영(`DEBUG=false`)에서는 401 + `WWW-Authenticate: Bearer` 이고 dev 멤버를 만들지 않는다.
DEBUG 에서만 `dev@dokilabs.local` 멤버로 들인다.

이 게이트는 원래 옛 `POST /conversations/{ref}/messages` 로 고정했다. 그 라우트가 은퇴한 뒤
(2026-10-29) 이 의존성을 쓰는 라우트는 dev 전용 `/api/v1/dev/chat/*` 뿐이고, 그 라우트는
DEBUG 가 아니면 404 가 먼저다. 그래서 의존성을 직접 불러 고정한다.

의존성은 `LoginRequired`(DomainError) 를 던지기만 하고 401 응답·`WWW-Authenticate` 는 전역
처리기가 만든다(ADR-0035 X10). 그래서 응답 꼴은 이 의존성 하나만 단 작은 앱을 전역 처리기와
함께 띄워 본다 — 실제 앱과 같은 `install_error_handlers` 를 지난다.
"""

import httpx
import pytest
from fastapi import Depends, FastAPI
from sqlalchemy import select

import app.api.deps as deps
from app.config import Settings
from app.db.session import get_db
from app.models import Member
from app.services.auth.errors import LoginRequired
from app.services.observability.error_code import install_error_handlers


def _settings(*, debug: bool) -> Settings:
    return Settings(
        _env_file=None,
        debug=debug,
        jwt_secret="test-secret-that-is-long-enough-1234567890",
        allowed_hosts="localhost",
    )


async def _dev_member(db):
    return await db.scalar(select(Member).where(Member.email == deps.DEV_MEMBER_EMAIL))


def _app_with_dependency(db) -> FastAPI:
    app = FastAPI()
    install_error_handlers(app)

    async def _override_db():
        yield db

    app.dependency_overrides[get_db] = _override_db

    @app.get("/who")
    async def who(member_id: int = Depends(deps.get_member_id_allow_dev)):
        return {"member_id": member_id}

    return app


async def test_no_token_with_debug_false_is_401_and_creates_no_dev_member(db, monkeypatch):
    monkeypatch.setattr(deps, "get_settings", lambda: _settings(debug=False))

    with pytest.raises(LoginRequired) as excinfo:
        await deps.get_member_id_allow_dev(member_id=None, db=db)

    assert excinfo.value.status_code == 401
    assert await _dev_member(db) is None


async def test_no_token_with_debug_false_answers_401_with_bearer_challenge(db, monkeypatch):
    monkeypatch.setattr(deps, "get_settings", lambda: _settings(debug=False))

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=_app_with_dependency(db)), base_url="http://test"
    ) as client:
        response = await client.get("/who")

    assert response.status_code == 401
    assert response.headers["WWW-Authenticate"] == "Bearer"
    assert response.json()["detail"] == "로그인이 필요합니다."
    assert await _dev_member(db) is None


async def test_no_token_with_debug_true_falls_back_to_one_dev_member(db, monkeypatch):
    monkeypatch.setattr(deps, "get_settings", lambda: _settings(debug=True))

    first = await deps.get_member_id_allow_dev(member_id=None, db=db)
    second = await deps.get_member_id_allow_dev(member_id=None, db=db)

    dev_member = await _dev_member(db)
    assert dev_member is not None
    assert first == second == dev_member.id


async def test_token_member_wins_over_the_fallback(db, monkeypatch):
    monkeypatch.setattr(deps, "get_settings", lambda: _settings(debug=False))

    assert await deps.get_member_id_allow_dev(member_id=7, db=db) == 7
    assert await _dev_member(db) is None
