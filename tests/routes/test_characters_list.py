from app.models.character.character import Character


async def _make(db, cid, name, handle=None, follower=0):
    db.add(Character(id=cid, voice_id=9, name=name, handle=handle, total_follower=follower))
    await db.flush()


async def test_list_returns_characters(client, db):
    await _make(db, 1, "Vivian", "vivian_ai", 18000)
    await _make(db, 2, "Iris", "iris_ai", 22000)

    r = await client.get("/api/v1/characters?limit=10")
    assert r.status_code == 200
    body = r.json()
    assert len(body["characters"]) == 2
    assert {c["name"] for c in body["characters"]} == {"Vivian", "Iris"}
    assert body["characters"][0]["id"] is not None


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


async def test_search_empty_query_rejected(client, db):
    r = await client.get("/api/v1/characters/search?q=")
    assert r.status_code == 422
