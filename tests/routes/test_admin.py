import pytest

from app.config import get_settings


@pytest.fixture
def admin_pw(monkeypatch):
    """관리자 비밀번호를 결정적으로 세팅(실제 .env 의존 제거)."""
    monkeypatch.setattr(get_settings(), "admin_password", "testpw", raising=False)
    return "testpw"


@pytest.fixture
def s3_on(monkeypatch):
    """S3를 켜진 것으로 보고 스토리지 함수들을 가짜로 대체."""
    store = {}
    monkeypatch.setattr("app.services.storage.s3_enabled", lambda: True)

    def _upload(*, content, filename, content_type=None):
        key = f"media/{len(store)}_{filename}"
        store[key] = {"key": key, "url": f"https://cdn.test/{key}", "size": len(content),
                      "last_modified": "2026-07-15T00:00:00"}
        return {"key": key, "url": store[key]["url"]}

    monkeypatch.setattr("app.services.storage.upload_image", _upload)
    monkeypatch.setattr("app.services.storage.list_images",
                        lambda: sorted(store.values(), key=lambda x: x["key"], reverse=True))
    monkeypatch.setattr("app.services.storage.delete_object", lambda key: store.pop(key, None))
    return store


async def _token(client, pw="testpw"):
    r = await client.post("/api/v1/admin/login", json={"password": pw})
    return r.json()["access_token"]


# ---------------- auth ----------------
async def test_login_rejects_wrong_password(client, admin_pw):
    r = await client.post("/api/v1/admin/login", json={"password": "nope"})
    assert r.status_code == 401


async def test_login_returns_token(client, admin_pw):
    r = await client.post("/api/v1/admin/login", json={"password": "testpw"})
    assert r.status_code == 200
    assert r.json()["access_token"]


async def test_login_disabled_when_no_password(client, monkeypatch):
    monkeypatch.setattr(get_settings(), "admin_password", "", raising=False)
    r = await client.post("/api/v1/admin/login", json={"password": "anything"})
    assert r.status_code == 401


async def test_images_requires_admin_token(client, admin_pw, s3_on):
    r = await client.get("/api/v1/admin/images")
    assert r.status_code == 401


async def test_user_access_token_is_not_admin(client, admin_pw, s3_on):
    from app.services.auth import create_access_token
    user_token = create_access_token(1)  # 일반 회원 토큰
    r = await client.get("/api/v1/admin/images", headers={"Authorization": f"Bearer {user_token}"})
    assert r.status_code == 401


# ---------------- image CRUD ----------------
async def test_upload_then_list_then_delete(client, admin_pw, s3_on):
    tok = await _token(client)
    auth = {"Authorization": f"Bearer {tok}"}

    up = await client.post("/api/v1/admin/images", headers=auth,
                           files={"file": ("cat.png", b"\x89PNG\r\n_data", "image/png")})
    assert up.status_code == 200
    key = up.json()["key"]
    assert up.json()["url"].startswith("https://cdn.test/")

    lst = await client.get("/api/v1/admin/images", headers=auth)
    assert lst.status_code == 200
    assert lst.json()["count"] == 1
    assert lst.json()["items"][0]["key"] == key

    dele = await client.delete(f"/api/v1/admin/images?key={key}", headers=auth)
    assert dele.status_code == 200 and dele.json()["deleted"] is True

    lst2 = await client.get("/api/v1/admin/images", headers=auth)
    assert lst2.json()["count"] == 0


async def test_upload_rejects_non_image(client, admin_pw, s3_on):
    tok = await _token(client)
    auth = {"Authorization": f"Bearer {tok}"}
    r = await client.post("/api/v1/admin/images", headers=auth,
                          files={"file": ("x.txt", b"hello", "text/plain")})
    assert r.status_code == 415


async def test_images_503_when_storage_disabled(client, admin_pw, monkeypatch):
    monkeypatch.setattr("app.services.storage.s3_enabled", lambda: False)
    tok = await _token(client)
    r = await client.get("/api/v1/admin/images", headers={"Authorization": f"Bearer {tok}"})
    assert r.status_code == 503


async def test_admin_page_served(client):
    r = await client.get("/admin")
    assert r.status_code == 200
    assert "관리자 로그인" in r.text
