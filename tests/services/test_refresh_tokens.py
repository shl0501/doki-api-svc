from datetime import datetime, timedelta, timezone

import pytest
from app.services.auth.errors import RefreshTokenInvalid

from app.models.member.auth_session import AuthSession
from app.models.member.member import Member
from app.services.auth.refresh_tokens import (
    generate_refresh_token,
    hash_refresh_token,
    issue_session,
    rotate_session,
)


def test_hash_is_deterministic_and_hides_raw():
    raw = generate_refresh_token()
    h = hash_refresh_token(raw)
    assert h == hash_refresh_token(raw)
    assert raw not in h
    assert len(h) == 64  # sha256 hex


async def test_issue_and_rotate(db):
    db.add(Member(id=1, status="active"))
    await db.flush()

    raw = await issue_session(db, member_id=1)
    assert isinstance(raw, str) and len(raw) > 20

    member_id, new_raw = await rotate_session(db, raw)
    assert member_id == 1
    assert new_raw != raw

    # 회전 후 옛 토큰은 무효
    with pytest.raises(RefreshTokenInvalid):
        await rotate_session(db, raw)


async def test_rotate_rejects_unknown_token(db):
    with pytest.raises(RefreshTokenInvalid):
        await rotate_session(db, "nonexistent")


async def test_rotate_rejects_expired_token(db):
    db.add(Member(id=1, status="active"))
    db.add(
        AuthSession(
            member_id=1,
            refresh_token_hash=hash_refresh_token("expired"),
            expires_at=datetime.now(timezone.utc) - timedelta(seconds=1),
        )
    )
    await db.flush()

    with pytest.raises(RefreshTokenInvalid) as exc:
        await rotate_session(db, "expired")
    assert exc.value.status_code == 401
