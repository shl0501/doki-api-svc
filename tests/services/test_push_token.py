"""푸시 토큰 등록의 계약.

핵심은 셋이다 — 같은 토큰을 몇 번 보내도 행이 늘지 않는다, 기기 주인이 바뀌면
이전 주인에게 가던 알림이 멈춘다, 남의 토큰은 해제할 수 없다.
"""

from sqlalchemy import func, select

from app.models import MemberDevice
from app.models.member.member import Member
from app.services.member import push_token


async def _member(db, email: str) -> Member:
    m = Member(email=email, nickname=email.split("@")[0], status="active")
    db.add(m)
    await db.commit()
    await db.refresh(m)
    return m


async def test_register_is_idempotent(db):
    me = await _member(db, "a@b.com")
    for _ in range(3):
        await push_token.register(db, member_id=me.id, token="tok-a", device_type="ios")
    total = await db.scalar(select(func.count()).select_from(MemberDevice))
    assert total == 1
    assert await push_token.tokens_for(db, me.id) == ["tok-a"]


async def test_same_device_new_owner_moves_the_token(db):
    me = await _member(db, "a@b.com")
    you = await _member(db, "c@d.com")
    await push_token.register(db, member_id=me.id, token="tok-a", device_type="ios")
    await push_token.register(db, member_id=you.id, token="tok-a", device_type="ios")

    total = await db.scalar(select(func.count()).select_from(MemberDevice))
    assert total == 1
    # 이전 주인에게는 더 가지 않는다 — 같은 폰에 다른 계정으로 로그인한 상황.
    assert await push_token.tokens_for(db, me.id) == []
    assert await push_token.tokens_for(db, you.id) == ["tok-a"]


async def test_unregister_only_own_token(db):
    me = await _member(db, "a@b.com")
    you = await _member(db, "c@d.com")
    await push_token.register(db, member_id=me.id, token="tok-a", device_type="ios")

    assert await push_token.unregister(db, member_id=you.id, token="tok-a") is False
    assert await push_token.tokens_for(db, me.id) == ["tok-a"]

    assert await push_token.unregister(db, member_id=me.id, token="tok-a") is True
    assert await push_token.tokens_for(db, me.id) == []


async def test_endpoint_requires_login(client):
    res = await client.post("/api/v1/me/push-token", json={"token": "tok-a"})
    assert res.status_code in (401, 403)


async def test_drop_tokens_ignores_owner(db):
    """FCM 이 죽었다고 답한 토큰은 주인과 무관하게 지운다."""
    me = await _member(db, "c@b.com")
    you = await _member(db, "d@b.com")
    await push_token.register(db, member_id=me.id, token="tok-a", device_type="ios")
    await push_token.register(db, member_id=you.id, token="tok-b", device_type="ios")

    assert await push_token.drop_tokens(db, ["tok-a", "tok-b"]) == 2
    assert await db.scalar(select(func.count()).select_from(MemberDevice)) == 0


async def test_drop_tokens_empty_is_noop(db):
    assert await push_token.drop_tokens(db, []) == 0
