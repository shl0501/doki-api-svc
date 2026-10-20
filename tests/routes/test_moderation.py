from sqlalchemy import select

from app.models.character.character import Character
from app.models.character.character_profile_card import CharacterProfileCard
from app.models.member.member import Member
from app.models.moderation.character_block import CharacterBlock
from app.models.moderation.content_report import ContentReport
from app.services.auth import create_access_token


def _auth(mid):
    return {"Authorization": f"Bearer {create_access_token(mid)}"}


async def _seed(db):
    db.add(Member(id=1, status="active"))
    db.add(Character(id=10, name="Vivian"))
    await db.flush()


async def test_create_report_persists_pending(client, db):
    await _seed(db)
    r = await client.post(
        "/api/v1/reports",
        headers=_auth(1),
        json={
            "target_type": "character",
            "target_id": 10,
            "reason": "other",
            "detail": "  부적절한 답변  ",
            "snapshot": "  원문 대사  ",
        },
    )
    assert r.status_code == 201
    body = r.json()
    assert body["status"] == "pending"

    report = await db.get(ContentReport, body["id"])
    assert report.member_id == 1
    # 공백은 strip, 빈 문자열은 None 으로 저장된다
    assert report.detail == "부적절한 답변"
    assert report.snapshot == "원문 대사"


async def test_create_report_requires_auth(client, db):
    await _seed(db)
    r = await client.post(
        "/api/v1/reports",
        json={"target_type": "character", "target_id": 10, "reason": "other"},
    )
    assert r.status_code == 401


async def test_block_then_list_then_unblock(client, db):
    await _seed(db)

    r = await client.post("/api/v1/characters/10/block", headers=_auth(1))
    assert r.status_code == 204

    r2 = await client.get("/api/v1/members/me/blocks", headers=_auth(1))
    assert r2.status_code == 200
    assert r2.json() == {"blocks": [{"character_id": 10, "name": "Vivian"}]}

    r3 = await client.delete("/api/v1/characters/10/block", headers=_auth(1))
    assert r3.status_code == 204

    r4 = await client.get("/api/v1/members/me/blocks", headers=_auth(1))
    assert r4.json() == {"blocks": []}


async def test_blocks_use_account_language(client, db):
    await _seed(db)
    member = await db.get(Member, 1)
    member.preferred_locale = "hi-IN"
    db.add(CharacterProfileCard(character_id=10, locale="hi", name="विवियन"))
    await db.flush()
    await client.post("/api/v1/characters/10/block", headers=_auth(1))

    response = await client.get("/api/v1/members/me/blocks", headers=_auth(1))
    assert response.json()["blocks"] == [{"character_id": 10, "name": "विवियन"}]


async def test_block_is_idempotent(client, db):
    await _seed(db)
    r = await client.post("/api/v1/characters/10/block", headers=_auth(1))
    assert r.status_code == 204
    # 재요청해도 성공이고 행은 하나만 남는다
    r2 = await client.post("/api/v1/characters/10/block", headers=_auth(1))
    assert r2.status_code == 204

    rows = (await db.scalars(select(CharacterBlock))).all()
    assert len(rows) == 1


async def test_block_missing_character_404(client, db):
    db.add(Member(id=1, status="active"))
    await db.flush()
    r = await client.post("/api/v1/characters/999/block", headers=_auth(1))
    assert r.status_code == 404


async def test_unblock_without_block_is_idempotent(client, db):
    await _seed(db)
    r = await client.delete("/api/v1/characters/10/block", headers=_auth(1))
    assert r.status_code == 204


async def test_list_blocks_orders_latest_first(client, db):
    await _seed(db)
    db.add(Character(id=11, name="Luna"))
    await db.flush()

    await client.post("/api/v1/characters/10/block", headers=_auth(1))
    await client.post("/api/v1/characters/11/block", headers=_auth(1))

    r = await client.get("/api/v1/members/me/blocks", headers=_auth(1))
    assert [b["character_id"] for b in r.json()["blocks"]] == [11, 10]


async def test_list_blocks_requires_auth(client, db):
    await _seed(db)
    r = await client.get("/api/v1/members/me/blocks")
    assert r.status_code == 401
