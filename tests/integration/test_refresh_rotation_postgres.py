"""같은 리프레시 토큰으로 회전 두 번이 겹치면 하나만 새 토큰을 받는다(PostgreSQL).

sqlite 스위트는 연결 하나라 두 트랜잭션이 겹치지 않는다. 그래서 실제 DB 에서 본다.
보려는 것: 먼저 회전한 쪽이 아직 commit 하지 않은 사이 같은 토큰으로 다른 요청이 오면,
그 요청은 401 이고 남는 세션은 먼저 회전한 쪽의 것 하나뿐이다(ADR-0002 「옛 토큰은 즉시 무효」).
"""

import asyncio

import pytest
from app.services.auth.errors import RefreshTokenInvalid
from sqlalchemy import func, select

from app.models.member.auth_session import AuthSession
from app.models.member.member import Member
from app.services.auth.refresh_tokens import hash_refresh_token, issue_session, rotate_session
from tests.integration.test_call_finalization_postgres import pg_factory as _pg_factory

pg_factory = _pg_factory
pytestmark = pytest.mark.asyncio


async def test_overlapping_rotations_of_one_token_issue_one_session(pg_factory):
    async with pg_factory.begin() as db:
        db.add(Member(id=1, status="active"))
        await db.flush()
        raw = await issue_session(db, member_id=1)

    async with pg_factory() as first, pg_factory() as second:
        _, first_new = await rotate_session(first, raw)

        async def rotate_second():
            try:
                result = await rotate_session(second, raw)
            except RefreshTokenInvalid as exc:
                await second.rollback()
                return exc
            await second.commit()
            return result

        # 두 번째 요청은 첫 번째가 commit 하기 전에 같은 토큰으로 들어온다.
        second_task = asyncio.create_task(rotate_second())
        await asyncio.sleep(0.2)
        await first.commit()
        second_result = await asyncio.wait_for(second_task, timeout=10)

    # 401 의 `WWW-Authenticate: Bearer` 는 전역 처리기가 붙인다(test_domain_error_handler).
    assert isinstance(second_result, RefreshTokenInvalid)
    assert second_result.status_code == 401

    async with pg_factory() as db:
        hashes = (await db.scalars(select(AuthSession.refresh_token_hash))).all()
        assert hashes == [hash_refresh_token(first_new)]
        assert await db.scalar(select(func.count()).select_from(AuthSession)) == 1
