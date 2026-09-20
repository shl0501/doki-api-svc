from datetime import date, datetime, timezone

from app.models.character.character import Character
from app.models.member.member import Member
from app.models.member.member_identity import MemberIdentity
from app.services.auth import create_access_token


def _auth(member_id: int) -> dict[str, str]:
    return {"Authorization": f"Bearer {create_access_token(member_id)}"}


async def _seed_viewers(db) -> None:
    db.add_all(
        [
            Member(id=1, status="active"),
            Member(id=2, status="active"),
            Member(id=3, status="active"),
        ]
    )
    await db.flush()
    verified_at = datetime.now(timezone.utc)
    db.add_all(
        [
            MemberIdentity(
                member_id=2,
                identity_verification_id="iv-minor",
                birth_date=date(2012, 1, 1),
                verified_at=verified_at,
            ),
            MemberIdentity(
                member_id=3,
                identity_verification_id="iv-adult",
                birth_date=date(1995, 1, 1),
                verified_at=verified_at,
            ),
        ]
    )
    db.add_all(
        [
            Character(
                id=1,
                name="전체 이용가",
                handle="all",
                is_active=True,
                audience_rating="ALL",
            ),
            Character(
                id=2,
                name="성인용",
                handle="adult",
                is_active=True,
                audience_rating="ADULT",
            ),
        ]
    )
    await db.flush()


async def test_character_list_hides_adult_until_verified_adult(client, db):
    await _seed_viewers(db)

    anonymous = await client.get("/api/v1/characters")
    unverified = await client.get("/api/v1/characters", headers=_auth(1))
    minor = await client.get("/api/v1/characters", headers=_auth(2))
    adult = await client.get("/api/v1/characters", headers=_auth(3))

    assert [row["id"] for row in anonymous.json()["characters"]] == [1]
    assert [row["id"] for row in unverified.json()["characters"]] == [1]
    assert [row["id"] for row in minor.json()["characters"]] == [1]
    assert [row["id"] for row in adult.json()["characters"]] == [1, 2]
    assert adult.json()["characters"][1]["audience_rating"] == "ADULT"


async def test_direct_adult_profile_explains_verification_and_age_failures(client, db):
    await _seed_viewers(db)

    anonymous = await client.get("/api/v1/characters/2")
    unverified = await client.get("/api/v1/characters/2", headers=_auth(1))
    minor = await client.get("/api/v1/characters/2", headers=_auth(2))
    adult = await client.get("/api/v1/characters/2", headers=_auth(3))

    assert anonymous.status_code == 403
    assert anonymous.json()["detail"]["code"] == "IDENTITY_VERIFICATION_REQUIRED"
    assert unverified.status_code == 403
    assert unverified.json()["detail"]["code"] == "IDENTITY_VERIFICATION_REQUIRED"
    assert minor.status_code == 403
    assert minor.json()["detail"]["code"] == "ADULT_REQUIRED"
    assert adult.status_code == 200
    assert adult.json()["audience_rating"] == "ADULT"
