"""홈 캐릭터 칩 — 칩 목록·칩으로 거른 목록·운영 API.

칩을 앱에 박지 않고 서버 행으로 둔 이유는 앱 심사 없이 칩을 더하고 고치려는 것이다.
그래서 여기서는 운영 API 로 바꾼 값이 다음 앱 요청에 그대로 나오는지를 본다.
"""

import pytest

from app.config import get_settings
from app.models.character.character import Character
from app.models.character.character_category import CharacterCategory, CharacterCategoryMember

ADMIN_TOKEN = "admin-category-test-token-0123456789"
ADMIN = {"X-Admin-Token": ADMIN_TOKEN}


@pytest.fixture(autouse=True)
def admin_token(monkeypatch):
    monkeypatch.setattr(get_settings(), "admin_api_token", ADMIN_TOKEN, raising=False)


async def _seed(db):
    for cid, name in [(1, "Seoyeon"), (2, "Haeun"), (3, "Minjun")]:
        db.add(Character(id=cid, name=name, is_active=True))
    db.add(CharacterCategory(id=1, key="male", labels={"ko": "남자", "en": "Male"}, sort_order=10))
    db.add(CharacterCategory(id=2, key="female", labels={"ko": "여자", "en": "Female"}, sort_order=20))
    db.add(CharacterCategory(id=3, key="anime", labels={"ko": "애니"}, sort_order=30, is_active=False))
    await db.flush()
    db.add(CharacterCategoryMember(category_id=1, character_id=3))
    db.add(CharacterCategoryMember(category_id=2, character_id=1))
    db.add(CharacterCategoryMember(category_id=2, character_id=2))
    db.add(CharacterCategoryMember(category_id=3, character_id=3))
    await db.flush()


async def _ids(client, category):
    body = (await client.get(f"/api/v1/characters?category={category}")).json()
    return [c["id"] for c in body["characters"]]


async def test_lists_active_categories_in_order_with_locale_labels(client, db):
    await _seed(db)

    ko = (await client.get("/api/v1/characters/categories?locale=ko")).json()
    en = (await client.get("/api/v1/characters/categories?locale=en")).json()

    assert ko == {"all_label": "전체", "categories": [
        {"key": "male", "label": "남자"}, {"key": "female", "label": "여자"},
    ]}
    assert [c["label"] for c in en["categories"]] == ["Male", "Female"]
    assert en["all_label"] == "All"


async def test_missing_locale_label_falls_back_to_korean(client, db):
    await _seed(db)
    await client.put("/api/v1/admin/content/categories/anime", json={"is_active": True}, headers=ADMIN)

    ja = (await client.get("/api/v1/characters/categories?locale=ja")).json()

    assert {"key": "anime", "label": "애니"} in ja["categories"]


async def test_list_filters_by_category(client, db):
    await _seed(db)

    assert await _ids(client, "female") == [1, 2]
    assert await _ids(client, "male") == [3]


async def test_inactive_or_unknown_category_lists_nobody(client, db):
    await _seed(db)

    assert await _ids(client, "anime") == []
    assert await _ids(client, "nope") == []


async def test_list_without_category_is_unchanged(client, db):
    await _seed(db)

    body = (await client.get("/api/v1/characters")).json()

    assert [c["id"] for c in body["characters"]] == [1, 2, 3]


async def test_admin_adds_category_and_it_reaches_app_without_release(client, db):
    await _seed(db)

    r = await client.put(
        "/api/v1/admin/content/categories/idol",
        json={"labels": {"ko": "아이돌", "en": "Idol"}, "sort_order": 15},
        headers=ADMIN,
    )
    assert r.status_code == 200
    r = await client.put(
        "/api/v1/admin/content/categories/idol/characters",
        json={"character_ids": [2, 2, 1]},
        headers=ADMIN,
    )
    assert r.json()["character_ids"] == [1, 2]

    chips = (await client.get("/api/v1/characters/categories")).json()["categories"]
    assert [c["key"] for c in chips] == ["male", "idol", "female"]
    assert await _ids(client, "idol") == [1, 2]


async def test_admin_members_replace_previous_set(client, db):
    await _seed(db)

    await client.put(
        "/api/v1/admin/content/categories/female/characters",
        json={"character_ids": [2]},
        headers=ADMIN,
    )

    assert await _ids(client, "female") == [2]


async def test_admin_rejects_new_category_without_labels_and_unknown_characters(client, db):
    await _seed(db)

    r = await client.put("/api/v1/admin/content/categories/new", json={}, headers=ADMIN)
    assert r.status_code == 422
    r = await client.put(
        "/api/v1/admin/content/categories/female/characters",
        json={"character_ids": [1, 99]},
        headers=ADMIN,
    )
    assert r.status_code == 422
    assert r.json()["detail"]["character_ids"] == [99]
    assert await _ids(client, "female") == [1, 2]


async def test_admin_lists_inactive_categories_and_requires_token(client, db):
    await _seed(db)

    assert (await client.get("/api/v1/admin/content/categories")).status_code == 401
    body = (await client.get("/api/v1/admin/content/categories", headers=ADMIN)).json()
    assert [c["key"] for c in body] == ["male", "female", "anime"]
    assert body[2]["is_active"] is False


async def test_admin_unknown_category_members_is_404(client, db):
    await _seed(db)

    r = await client.put(
        "/api/v1/admin/content/categories/nope/characters",
        json={"character_ids": [1]},
        headers=ADMIN,
    )
    assert r.status_code == 404
