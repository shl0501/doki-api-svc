"""토큰 없는 요청의 dev 멤버 폴백(`app.api.deps.get_member_id_allow_dev`).

운영(`DEBUG=false`)에서는 401 + `WWW-Authenticate: Bearer` 이고 dev 멤버를 만들지 않는다.
DEBUG 에서만 `dev@dokilabs.local` 멤버로 들인다.

이 게이트는 원래 옛 `POST /conversations/{ref}/messages` 로 고정했다. 그 라우트가 은퇴한 뒤
(2026-10-29) 이 의존성을 쓰는 라우트는 dev 전용 `/api/v1/dev/chat/*` 뿐이고, 그 라우트는
DEBUG 가 아니면 404 가 먼저다. 그래서 의존성을 직접 불러 고정한다.
"""

import pytest
from fastapi import HTTPException
from sqlalchemy import select

import app.api.deps as deps
from app.config import Settings
from app.models import Member


def _settings(*, debug: bool) -> Settings:
    return Settings(
        _env_file=None,
        debug=debug,
        jwt_secret="test-secret-that-is-long-enough-1234567890",
        allowed_hosts="localhost",
    )


async def _dev_member(db):
    return await db.scalar(select(Member).where(Member.email == deps.DEV_MEMBER_EMAIL))


async def test_no_token_with_debug_false_is_401_and_creates_no_dev_member(db, monkeypatch):
    monkeypatch.setattr(deps, "get_settings", lambda: _settings(debug=False))

    with pytest.raises(HTTPException) as excinfo:
        await deps.get_member_id_allow_dev(member_id=None, db=db)

    assert excinfo.value.status_code == 401
    assert excinfo.value.headers["WWW-Authenticate"] == "Bearer"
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
