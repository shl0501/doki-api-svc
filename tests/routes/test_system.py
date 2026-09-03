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
