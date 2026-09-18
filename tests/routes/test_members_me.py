import pytest

from app.models.character.character import Character
from app.models.character.character_follow import CharacterFollow
from app.models.credit.user_credit import UserCredit
from app.services.auth import create_access_token


def _auth(member_id):
    return {"Authorization": f"Bearer {create_access_token(member_id)}"}


async def _make_member(db, mid, **kw):
    from app.models.member.member import Member
    m = Member(id=mid, status="active", **kw)
    db.add(m)
    await db.flush()
    return m


async def test_me_returns_profile(client, db):
    await _make_member(db, 1, email="u@ex.com", nickname="유저")
    db.add(UserCredit(id=1, user_id=1, paid_credit=2400, free_credit=0, total_credit=2400))
    db.add(Character(id=1))
    db.add(CharacterFollow(id=1, member_id=1, character_id=1))
    await db.flush()

    r = await client.get("/api/v1/members/me", headers=_auth(1))
    assert r.status_code == 200
    body = r.json()
    assert body["email"] == "u@ex.com"
    assert body["credit_balance"] == 2400
    assert body["following_count"] == 1


async def test_me_requires_auth(client, db):
    r = await client.get("/api/v1/members/me")
    assert r.status_code == 401


async def test_me_zero_credit_when_no_row(client, db):
    await _make_member(db, 1)
    r = await client.get("/api/v1/members/me", headers=_auth(1))
    assert r.json()["credit_balance"] == 0


async def test_me_401_when_member_missing(client, db):
    # member 행을 만들지 않고 토큰만 발급 — 탈퇴·삭제된 회원의 토큰과 같은 상태. 인증 단계에서 끊는다.
    r = await client.get("/api/v1/members/me", headers=_auth(12345))
    assert r.status_code == 401
