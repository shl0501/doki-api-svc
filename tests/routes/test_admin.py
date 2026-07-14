import pytest

from app.config import get_settings


@pytest.fixture
def admin_pw(monkeypatch):
    """관리자 비밀번호를 결정적으로 세팅(실제 .env 의존 제거)."""
    monkeypatch.setattr(get_settings(), "admin_password", "testpw", raising=False)
    return "testpw"


@pytest.fixture
def s3_on(monkeypatch):
    """S3를 켜진 것으로 보고 스토리지 함수들을 인메모리 가짜로 대체."""
    store = {}  # asset_id -> asset dict

    monkeypatch.setattr("app.services.storage.s3_enabled", lambda: True)

    def _upload(*, character_id, category, content, filename, content_type=None):
        asset_id = f"asset{len(store)}"
        key = f"characters/{character_id}/{category}/{asset_id}/original"
        store[asset_id] = {
            "character_id": character_id, "category": category, "asset_id": asset_id,
            "url": f"https://cdn.test/{key}",
            "variants": [{"variant": "original", "url": f"https://cdn.test/{key}", "size": len(content)}],
            "last_modified": "2026-07-15T00:00:00",
        }
        return {"character_id": character_id, "category": category, "asset_id": asset_id,
                "key": key, "url": store[asset_id]["url"]}

    def _list(character_id, category=None):
        return [a for a in store.values()
                if a["character_id"] == character_id and (category is None or a["category"] == category)]

    def _delete(character_id, category, asset_id):
        return 1 if store.pop(asset_id, None) else 0

    monkeypatch.setattr("app.services.storage.upload", _upload)
    monkeypatch.setattr("app.services.storage.list_assets", _list)
    monkeypatch.setattr("app.services.storage.delete_asset", _delete)
    return store


async def _token(client, pw="testpw"):
    r = await client.post("/api/v1/admin/login", json={"password": pw})
    return r.json()["access_token"]


def _auth(tok):
    return {"Authorization": f"Bearer {tok}"}


# ---------------- auth ----------------
async def test_login_rejects_wrong_password(client, admin_pw):
    r = await client.post("/api/v1/admin/login", json={"password": "nope"})
    assert r.status_code == 401


async def test_login_returns_token(client, admin_pw):
    r = await client.post("/api/v1/admin/login", json={"password": "testpw"})
    assert r.status_code == 200 and r.json()["access_token"]


async def test_login_disabled_when_no_password(client, monkeypatch):
    monkeypatch.setattr(get_settings(), "admin_password", "", raising=False)
    r = await client.post("/api/v1/admin/login", json={"password": "anything"})
    assert r.status_code == 401


async def test_media_requires_admin_token(client, s3_on):
    r = await client.get("/api/v1/admin/characters/42/media")
    assert r.status_code == 401


async def test_user_access_token_is_not_admin(client, s3_on):
    from app.services.auth import create_access_token
    r = await client.get("/api/v1/admin/characters/42/media",
                         headers=_auth(create_access_token(1)))
    assert r.status_code == 401


# ---------------- character-scoped media CRUD ----------------
async def test_upload_list_delete_scoped_to_character_and_category(client, admin_pw, s3_on):
    tok = await _token(client)

    up = await client.post("/api/v1/admin/characters/42/media", headers=_auth(tok),
                           data={"category": "shorts"},
                           files={"file": ("clip.mp4", b"\x00\x00fakevideo", "video/mp4")})
    assert up.status_code == 201
    body = up.json()
    assert body["character_id"] == 42 and body["category"] == "shorts"
    asset_id = body["asset_id"]
    assert body["key"].startswith("characters/42/shorts/")

    # 캐릭터+카테고리 필터 목록
    lst = await client.get("/api/v1/admin/characters/42/media?category=shorts", headers=_auth(tok))
    assert lst.status_code == 200 and lst.json()["count"] == 1
    assert lst.json()["items"][0]["asset_id"] == asset_id

    # 다른 캐릭터엔 안 보임
    other = await client.get("/api/v1/admin/characters/99/media", headers=_auth(tok))
    assert other.json()["count"] == 0

    # 삭제
    dele = await client.delete(f"/api/v1/admin/characters/42/media/{asset_id}?category=shorts",
                               headers=_auth(tok))
    assert dele.status_code == 200 and dele.json()["deleted"] is True

    lst2 = await client.get("/api/v1/admin/characters/42/media", headers=_auth(tok))
    assert lst2.json()["count"] == 0


async def test_upload_rejects_invalid_category(client, admin_pw, s3_on):
    tok = await _token(client)
    r = await client.post("/api/v1/admin/characters/42/media", headers=_auth(tok),
                          data={"category": "bogus"},
                          files={"file": ("a.png", b"x", "image/png")})
    assert r.status_code == 422


async def test_upload_rejects_unsupported_type(client, admin_pw, s3_on):
    tok = await _token(client)
    r = await client.post("/api/v1/admin/characters/42/media", headers=_auth(tok),
                          data={"category": "gallery"},
                          files={"file": ("a.txt", b"x", "text/plain")})
    assert r.status_code == 415


async def test_media_503_when_storage_disabled(client, admin_pw, monkeypatch):
    monkeypatch.setattr("app.services.storage.s3_enabled", lambda: False)
    tok = await _token(client)
    r = await client.get("/api/v1/admin/characters/42/media", headers=_auth(tok))
    assert r.status_code == 503
