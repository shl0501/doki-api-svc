"""토큰이 가리키는 회원이 DB 에 없으면(탈퇴·삭제·리셋) 인증 실패로 다룬다.

access token 은 서명만 검증하는 JWT 라 회원 행이 사라진 뒤에도 만료 전까지 '유효'하다.
그 상태로 통과시키면 쓰기 요청이 member FK 위반으로 500 이 나고, 클라이언트는 401 이
아니라서 재로그인 경로를 타지 못한다(2026-09-04 로컬에서 통화 시작 실패로 재현).
"""

import pytest

from app.models.member.member import Member
from app.services.auth import create_access_token


def _auth(member_id: int) -> dict[str, str]:
    return {"Authorization": f"Bearer {create_access_token(member_id)}"}


async def test_required_auth_rejects_token_of_member_that_never_existed(client):
    response = await client.get("/api/v1/members/me", headers=_auth(7))

    assert response.status_code == 401
    assert response.headers["WWW-Authenticate"] == "Bearer"
    assert "회원" in response.json()["detail"]


async def test_required_auth_rejects_token_after_member_is_deleted(client, db):
    member = Member(id=1, status="active", nickname="탈퇴예정")
    db.add(member)
    await db.flush()
    token = _auth(1)
    assert (await client.get("/api/v1/members/me", headers=token)).status_code == 200

    await db.delete(member)
    await db.flush()

    response = await client.get("/api/v1/members/me", headers=token)
    assert response.status_code == 401
    assert response.headers["WWW-Authenticate"] == "Bearer"


async def test_optional_auth_treats_missing_member_as_anonymous(client):
    # 공개 목록은 stale 토큰으로도 익명으로 열람된다 — 401 도 500 도 아니다.
    response = await client.get("/api/v1/characters", headers=_auth(7))

    assert response.status_code == 200


async def test_stream_dependency_checks_existence_with_a_short_session(tmp_path, monkeypatch):
    """SSE 라우트는 요청 세션을 잡지 않으려고 전용 의존성을 쓴다. 같은 규칙이어야 한다."""
    from fastapi.security import HTTPAuthorizationCredentials
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    from app.api.routes import conversation_stream
    from app.db.base import Base
    from app.errors import Unauthorized

    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'auth.db'}")
    async with engine.begin() as connection:
        # 회원 번호는 거래 당사자 번호라 회원을 만들면 당사자 행도 생긴다.
        await connection.run_sync(
            Base.metadata.create_all, tables=[Base.metadata.tables["party"], Member.__table__]
        )
    maker = async_sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr(conversation_stream, "AsyncSessionLocal", maker)

    def credentials(member_id: int) -> HTTPAuthorizationCredentials:
        return HTTPAuthorizationCredentials(scheme="Bearer", credentials=create_access_token(member_id))

    try:
        async with maker() as db:
            db.add(Member(id=5, status="active"))
            await db.commit()

        assert await conversation_stream.get_stream_member_id(credentials(5)) == 5
        # 응답의 `WWW-Authenticate: Bearer` 는 전역 처리기가 붙인다(위 라우트 테스트가 본다).
        with pytest.raises(Unauthorized) as excinfo:
            await conversation_stream.get_stream_member_id(credentials(6))
        assert excinfo.value.status_code == 401
        with pytest.raises(Unauthorized) as excinfo:
            await conversation_stream.get_stream_member_id(None)
        assert excinfo.value.status_code == 401
    finally:
        await engine.dispose()


async def test_broken_access_token_is_401_authentication_failed_with_bearer_challenge(client):
    response = await client.get(
        "/api/v1/members/me", headers={"Authorization": "Bearer not-a-jwt"}
    )

    assert response.status_code == 401
    assert response.headers["WWW-Authenticate"] == "Bearer"
    assert response.json()["detail"] == "Authentication failed"


async def test_social_login_failure_keeps_the_sentence_the_ios_app_compares(client, monkeypatch):
    """iOS `AuthAPI.swift` 가 로그인 401 의 detail `"Authentication failed"` 를 문자열로 비교한다."""
    from app.api.routes import auth as auth_routes

    async def _claims_without_sub(_token, _jwks):
        return {"email": "x@example.com"}

    monkeypatch.setattr(auth_routes, "verify_apple_id_token", _claims_without_sub)

    response = await client.post("/api/v1/auth/apple", json={"id_token": "token-value-x"})

    assert response.status_code == 401
    assert response.headers["WWW-Authenticate"] == "Bearer"
    assert response.json()["detail"] == "Authentication failed"


async def test_unknown_refresh_token_is_401_with_bearer_challenge(client):
    response = await client.post("/api/v1/auth/refresh", json={"refresh_token": "nonexistent"})

    assert response.status_code == 401
    assert response.headers["WWW-Authenticate"] == "Bearer"
    assert response.json()["detail"] == "리프레시 토큰이 유효하지 않습니다."
