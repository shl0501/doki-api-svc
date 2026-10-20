from app.models.character.character import Character
from app.models.character.character_profile_card import CharacterProfileCard
from app.models.member.member import Member
from app.services.auth import create_access_token


async def _make(db, cid, name, handle=None, *, active=True):
    db.add(
        Character(
            id=cid,

            name=name,
            handle=handle,
            is_active=active,
        )
    )
    await db.flush()


async def test_list_returns_characters(client, db):
    await _make(db, 1, "Vivian", "vivian_ai")
    await _make(db, 2, "Iris", "iris_ai")

    r = await client.get("/api/v1/characters?limit=10")
    assert r.status_code == 200
    body = r.json()
    assert len(body["characters"]) == 2
    assert {c["name"] for c in body["characters"]} == {"Vivian", "Iris"}
    assert body["characters"][0]["id"] is not None


async def test_list_excludes_inactive_characters(client, db):
    await _make(db, 1, "Vivian", "vivian_ai")
    await _make(db, 2, "Draft", "draft_ai", active=False)

    body = (await client.get("/api/v1/characters?limit=10")).json()

    assert [character["name"] for character in body["characters"]] == ["Vivian"]


async def test_list_paginates(client, db):
    for i in range(1, 6):
        await _make(db, i, f"C{i}")
    first = (await client.get("/api/v1/characters?limit=2")).json()
    assert len(first["characters"]) == 2
    assert first["next_cursor"]
    second = (await client.get(f"/api/v1/characters?limit=2&cursor={first['next_cursor']}")).json()
    assert len(second["characters"]) == 2
    ids_first = {c["id"] for c in first["characters"]}
    ids_second = {c["id"] for c in second["characters"]}
    assert ids_first.isdisjoint(ids_second)


async def test_list_pagination_and_cursor_only_count_active_characters(client, db):
    await _make(db, 1, "C1")
    await _make(db, 2, "Draft 2", active=False)
    await _make(db, 3, "C3")
    await _make(db, 4, "Draft 4", active=False)
    await _make(db, 5, "C5")

    first = (await client.get("/api/v1/characters?limit=2")).json()
    second = (
        await client.get(
            f"/api/v1/characters?limit=2&cursor={first['next_cursor']}"
        )
    ).json()

    assert [character["id"] for character in first["characters"]] == [1, 3]
    assert first["next_cursor"] is not None
    assert [character["id"] for character in second["characters"]] == [5]
    assert second["next_cursor"] is None


async def test_last_page_has_no_cursor(client, db):
    for i in range(1, 4):
        await _make(db, i, f"C{i}")
    r = (await client.get("/api/v1/characters?limit=10")).json()
    assert r["next_cursor"] is None


async def test_search_by_name(client, db):
    await _make(db, 1, "Vivian", "vivian_ai")
    await _make(db, 2, "Iris", "iris_ai")
    r = await client.get("/api/v1/characters/search?q=viv")
    assert r.status_code == 200
    names = [c["name"] for c in r.json()["characters"]]
    assert names == ["Vivian"]


async def test_list_and_search_use_account_or_requested_language(client, db):
    await _make(db, 1, "이서연", "lee-seoyeon")
    db.add(Member(id=1, status="active", preferred_locale="hi-IN"))
    db.add_all([
        CharacterProfileCard(character_id=1, locale="hi", name="ली सोयोन", description="हिंदी"),
        CharacterProfileCard(character_id=1, locale="en", name="Lee Seoyeon"),
        CharacterProfileCard(character_id=1, locale="ja", name="イ・ソヨン"),
        CharacterProfileCard(character_id=1, locale="es", name="Lee Seoyeon ES"),
    ])
    await db.flush()

    headers = {"Authorization": f"Bearer {create_access_token(1)}"}
    account = (await client.get("/api/v1/characters", headers=headers)).json()["characters"]
    assert account[0]["name"] == "ली सोयोन"
    assert account[0]["description"] == "हिंदी"
    search = (await client.get("/api/v1/characters/search", params={"q": "सोयोन"}, headers=headers)).json()
    assert [item["name"] for item in search["characters"]] == ["ली सोयोन"]
    korean = (await client.get("/api/v1/characters", params={"locale": "ko"}, headers=headers)).json()
    assert korean["characters"][0]["name"] == "이서연"
    for locale, name in (("en", "Lee Seoyeon"), ("ja", "イ・ソヨン"), ("es", "Lee Seoyeon ES")):
        translated = (await client.get("/api/v1/characters", params={"locale": locale})).json()
        assert translated["characters"][0]["name"] == name
    invalid = await client.get("/api/v1/characters", params={"locale": "unknown"})
    assert invalid.status_code == 422


async def test_search_excludes_inactive_characters(client, db):
    await _make(db, 1, "Vivian", "vivian_ai")
    await _make(db, 2, "Vivian Draft", "vivian_draft", active=False)

    body = (await client.get("/api/v1/characters/search?q=viv")).json()

    assert [character["name"] for character in body["characters"]] == ["Vivian"]


async def test_search_empty_query_rejected(client, db):
    r = await client.get("/api/v1/characters/search?q=")
    assert r.status_code == 422


WEB = {"X-Client-Platform": "web"}


async def test_web_lists_new_inactive_characters_but_not_hidden_ones(client, db):
    """웹은 켜지 않은 새 캐릭터를 띄운다. `hidden_ids`(내린 유이·정다은 등)는 웹도 뺀다.
    앱(헤더 없음·ios)은 그대로다. 안드로이드는 스위치를 따른다."""
    from tests.app_settings_seed import set_app_setting

    await _make(db, 2, "Live", "live")
    await _make(db, 3, "Yui", "yui", active=False)
    await _make(db, 7, "Daeun", "daeun", active=False)
    await _make(db, 10, "Harin", "kang-harin", active=False)
    await _make(db, 11, "Jiwoo", "han-jiwoo", active=False)
    await _make(db, 12, "Seorin", "yoon-seorin", active=False)
    await set_app_setting(db, "character.hidden_ids", "1,3,7")

    web = (await client.get("/api/v1/characters?limit=20", headers=WEB)).json()
    assert [c["id"] for c in web["characters"]] == [2, 10, 11, 12]

    for headers in ({}, {"X-Client-Platform": "ios"}):
        app = (await client.get("/api/v1/characters?limit=20", headers=headers)).json()
        assert [c["id"] for c in app["characters"]] == [2]

    # 안드로이드는 `android.all_characters_enabled`(처음 값 true)면 웹과 같고, 끄면 앱 규칙이다.
    android = {"X-Client-Platform": "android"}
    listed = (await client.get("/api/v1/characters?limit=20", headers=android)).json()
    assert [c["id"] for c in listed["characters"]] == [2, 10, 11, 12]
    found = (await client.get("/api/v1/characters/search?q=Seorin", headers=android)).json()
    assert [c["id"] for c in found["characters"]] == [12]
    await set_app_setting(db, "android.all_characters_enabled", "false")
    listed = (await client.get("/api/v1/characters?limit=20", headers=android)).json()
    assert [c["id"] for c in listed["characters"]] == [2]
    await set_app_setting(db, "android.all_characters_enabled", "true")

    found = (await client.get("/api/v1/characters/search?q=Seorin", headers=WEB)).json()
    assert [c["id"] for c in found["characters"]] == [12]
    assert (await client.get("/api/v1/characters/search?q=Yui", headers=WEB)).json()["characters"] == []
    assert (await client.get("/api/v1/characters/search?q=Seorin")).json()["characters"] == []


async def test_web_list_paginates_over_inactive_characters(client, db):
    for i in range(1, 6):
        await _make(db, i, f"C{i}", active=i % 2 == 0)

    first = (await client.get("/api/v1/characters?limit=3", headers=WEB)).json()
    assert [c["id"] for c in first["characters"]] == [1, 2, 3]
    second = (
        await client.get(f"/api/v1/characters?limit=3&cursor={first['next_cursor']}", headers=WEB)
    ).json()
    assert [c["id"] for c in second["characters"]] == [4, 5]
    assert second["next_cursor"] is None
