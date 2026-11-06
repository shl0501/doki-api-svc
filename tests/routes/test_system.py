import json

from app.config import get_settings


async def test_public_config_does_not_expose_secrets(client):
    response = await client.get("/api/v1/app/config")

    assert response.status_code == 200
    payload = response.json()
    assert "jwt_secret" not in payload
    assert "postgres_password" not in payload
    assert "openai_api_key" not in payload


async def test_public_config_exposes_only_complete_company_info(client, monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "legal_company_name", "도키랩스 주식회사")
    monkeypatch.setattr(settings, "legal_representative_name", "대표자")
    monkeypatch.setattr(settings, "legal_business_registration_number", "000-00-00000")
    monkeypatch.setattr(settings, "legal_mail_order_registration_number", "제2026-서울-0000호")
    monkeypatch.setattr(settings, "legal_address", "서울특별시 테스트로 1")
    monkeypatch.setattr(settings, "legal_phone", "02-0000-0000")
    monkeypatch.setattr(settings, "legal_support_email", "support@example.com")
    monkeypatch.setattr(settings, "privacy_officer_name", "개인정보 담당자")
    monkeypatch.setattr(settings, "privacy_officer_email", "privacy@example.com")

    response = await client.get("/api/v1/app/config")

    assert response.status_code == 200
    assert "도키랩스 주식회사" in response.json()["company_info"]
    assert response.json()["support_email"] == "support@example.com"
    localized = json.loads(response.json()["company_info.localized"])
    assert set(localized) == {"ko", "en", "ja", "hi", "es", "yue"}
    assert localized["ko"] == response.json()["company_info"]
    # 항목명만 바뀌고 값은 법에 적힌 그대로다.
    assert "Business name: 도키랩스 주식회사" in localized["en"]
    assert "公司名稱: 도키랩스 주식회사" in localized["yue"]
    assert "\n事業所所在地: 서울특별시" in localized["ja"]


async def test_public_config_hides_address_unit_even_from_db_override(client, db, monkeypatch):
    from app.models.system.app_config import AppConfig

    settings = get_settings()
    monkeypatch.setattr(settings, "legal_address", "서울특별시 테스트로 1, 2층 203호")
    db.add(AppConfig(key="company_info", value="사업장 주소: 서울특별시 테스트로 1, 2층 203호", is_public=True))
    await db.flush()

    payload = (await client.get("/api/v1/app/config")).json()
    assert payload["company_info"] == "사업장 주소: 서울특별시 노원구 월계동 500-17"


async def test_public_config_returns_only_public_rows(client):
    """`app_config` 에는 앱에 내려주면 안 되는 운영 설정도 산다."""
    response = await client.get("/api/v1/app/config")

    payload = response.json()
    assert payload["price.call_action_cost"] == "10"
    assert payload["guest.call_limit"] == "3"
    assert payload["guest.shorts_limit"] == "3"
    for private_key in (
        "stage.min_clips",
        "photo.cooldown_turns",
        "character.hidden_ids",
        "credit.bonus_expire_days",
    ):
        assert private_key not in payload
    # 앱이 요금·환불 안내 문구를 계산하도록 115 에서 공개로 돌렸다.
    assert payload["payment.self_cancel_days"] == "7"
    assert payload["credit.paid_expire_months"] == "12"
    # 앱에 박혀 있던 값(115). 바꿔도 재심사가 없다.
    for app_key in ("game.call_turn_limit", "game.girlfriend_stage", "explore.preferred_order", "action.categories"):
        assert app_key in payload


async def test_new_config_row_is_private_until_marked_public(client, db):
    from app.models.system.app_config import AppConfig

    db.add(AppConfig(key="ops.internal_note", value="secret"))
    await db.flush()

    payload = (await client.get("/api/v1/app/config")).json()

    assert "ops.internal_note" not in payload
