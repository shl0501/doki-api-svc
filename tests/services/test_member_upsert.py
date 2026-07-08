from app.models.member.member import Member
from app.models.member.member_social_auth import MemberSocialAuth
from app.services.member.upsert import get_or_create_social_member


async def test_creates_member_and_link_on_first_login(db):
    member, is_new = await get_or_create_social_member(
        db, social_type="google", social_id="sub-1", email="a@b.com", nickname="Amy"
    )
    assert is_new is True
    assert member.id is not None
    assert member.email == "a@b.com"
    assert member.status == "active"

    link = await db.scalar(
        MemberSocialAuth.__table__.select().where(MemberSocialAuth.social_account == "sub-1")
    )
    assert link is not None


async def test_returns_existing_member_on_repeat_login(db):
    first, _ = await get_or_create_social_member(
        db, social_type="google", social_id="sub-1", email="a@b.com", nickname="Amy"
    )
    second, is_new = await get_or_create_social_member(
        db, social_type="google", social_id="sub-1", email=None, nickname=None
    )
    assert is_new is False
    assert second.id == first.id


async def test_same_sub_different_provider_is_distinct(db):
    g, _ = await get_or_create_social_member(db, social_type="google", social_id="x", email=None, nickname=None)
    a, is_new = await get_or_create_social_member(db, social_type="apple", social_id="x", email=None, nickname=None)
    assert is_new is True
    assert a.id != g.id
