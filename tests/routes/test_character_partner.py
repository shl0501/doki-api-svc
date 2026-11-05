"""캐릭터 `partner`(girlfriend/boyfriend) — 목록·탐색·상세가 같은 규칙으로 싣는다."""

import pytest

from app.models.character.character import Character
from app.models.character.character_media import CharacterMedia
from app.models.media.file_store import FileStore
from app.models.media.media import Media
from app.services.character.partner import partner_for_gender


@pytest.mark.parametrize(
    "gender, expected",
    [
        ("남성", "boyfriend"),
        (" 남자 ", "boyfriend"),
        ("Male", "boyfriend"),
        ("M", "boyfriend"),
        ("  MALE\n", "boyfriend"),
        ("여성", "girlfriend"),
        ("female", "girlfriend"),
        ("", "girlfriend"),
        (None, "girlfriend"),
        ("알 수 없음", "girlfriend"),
    ],
)
def test_partner_for_gender(gender, expected):
    assert partner_for_gender(gender) == expected


async def _make(db):
    db.add_all(
        [
            Character(id=1, name="Minji", handle="minji", gender="여성", is_active=True),
            Character(id=2, name="Junho", handle="junho", gender="남성", is_active=True),
            Character(id=3, name="Old", handle="old", gender=None, is_active=True),
        ]
    )
    await db.flush()


async def test_character_list_carries_partner(client, db):
    await _make(db)

    body = (await client.get("/api/v1/characters?limit=10")).json()

    assert {c["id"]: c["partner"] for c in body["characters"]} == {
        1: "girlfriend",
        2: "boyfriend",
        3: "girlfriend",
    }


async def test_character_search_carries_partner(client, db):
    await _make(db)

    body = (await client.get("/api/v1/characters/search?q=Junho")).json()

    assert [c["partner"] for c in body["characters"]] == ["boyfriend"]


async def test_character_detail_carries_partner(client, db):
    await _make(db)

    male = (await client.get("/api/v1/characters/2")).json()
    female = (await client.get("/api/v1/characters/1")).json()
    unknown = (await client.get("/api/v1/characters/3")).json()

    assert male["partner"] == "boyfriend"
    assert female["partner"] == "girlfriend"
    assert unknown["partner"] == "girlfriend"


async def test_explore_card_carries_partner(client, db):
    await _make(db)
    for cid in (1, 2):
        m = Media(media_type="video", status="ready")
        db.add(m)
        await db.flush()
        db.add(FileStore(media_id=m.id, variant_type="original", key=f"api-svc/characters/{cid}/v/original.mp4", size_byte=1))
        db.add(CharacterMedia(character_id=cid, media_id=m.id, usage_type="explore_video", content_order=0))
    await db.flush()

    body = (await client.get("/api/v1/explore")).json()

    assert {c["id"]: c["partner"] for c in body["characters"]} == {1: "girlfriend", 2: "boyfriend"}
