import pytest
from sqlalchemy.exc import IntegrityError

from app.models.member.member import Member
from app.models.member.member_social_auth import MemberSocialAuth


async def test_member_has_email(db):
    m = Member(id=1, status="active", email="user@example.com", nickname="재원")
    db.add(m)
    await db.flush()
    assert m.email == "user@example.com"


async def test_social_auth_unique_per_type_account(db):
    db.add(Member(id=1, status="active"))
    await db.flush()
    db.add(MemberSocialAuth(id=1, member_id=1, social_type="google", social_account="sub-123"))
    await db.flush()
    db.add(MemberSocialAuth(id=2, member_id=1, social_type="google", social_account="sub-123"))
    with pytest.raises(IntegrityError):
        await db.flush()
