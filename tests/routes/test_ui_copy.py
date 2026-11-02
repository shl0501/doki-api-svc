"""화면 문구표(`ui.copy`): 공개 설정으로 나가고, 운영 API 는 모양이 틀린 값을 저장하지 않는다."""

import json

import pytest

from app.config import get_settings
from app.services import app_settings

ADMIN_TOKEN = "admin-ui-copy-test-token-0123456789"
ADMIN = {"X-Admin-Token": ADMIN_TOKEN}


@pytest.fixture(autouse=True)
def admin_token(monkeypatch):
    monkeypatch.setattr(get_settings(), "admin_api_token", ADMIN_TOKEN, raising=False)


async def _put(client, value):
    return await client.put("/api/v1/admin/content/config/ui.copy", json={"value": value}, headers=ADMIN)


async def test_copy_table_is_public_and_starts_empty(client, db):
    config = (await client.get("/api/v1/app/config")).json()
    assert json.loads(config["ui.copy"]) == {}


async def test_admin_saves_valid_copy_and_app_sees_it(client, db):
    table = {"넘겨보며 찾기": {"ko": "둘러보기", "en": "Browse", "ja": "見てみる"}}
    r = await _put(client, json.dumps(table, ensure_ascii=False))
    assert r.status_code == 200, r.text
    config = (await client.get("/api/v1/app/config")).json()
    assert json.loads(config["ui.copy"]) == table


@pytest.mark.parametrize(
    "value",
    [
        "not json",
        "[]",
        '{"": {"ko": "x"}}',
        '{"홈": {}}',
        '{"홈": "Home"}',
        '{"홈": {"fr": "Accueil"}}',
        '{"홈": {"en": ""}}',
        '{"홈": {"en": 3}}',
    ],
)
async def test_admin_rejects_malformed_copy(client, db, value):
    r = await _put(client, value)
    assert r.status_code == 422, (value, r.text)
    config = (await client.get("/api/v1/app/config")).json()
    assert json.loads(config["ui.copy"]) == {}


def test_parser_accepts_every_app_language():
    table = {"홈": {lang: f"home-{lang}" for lang in ("ko", "en", "ja", "hi", "es")}}
    assert app_settings.UI_COPY.parse(json.dumps(table)) == table
