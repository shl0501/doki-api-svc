"""앱 WebView 용 본인인증 페이지(`/api/v1/identity/app-verify`).

페이지는 토큰 없이 열리고, KCP 창을 띄운 뒤 결과 id 를 약속된 주소(done)로 넘긴다.
결과 확정은 앱이 `/identity/verify` 로 하므로 여기서 볼 것은 셋이다 — 채널 설정이
페이지에 제대로 실리는지, 채널이 없을 때 사람이 읽을 안내가 나오는지, 앱이 가로챌
주소가 바뀌지 않았는지.
"""

import json
import re
from datetime import date, timedelta

import pytest

from app.config import get_settings
from app.models.terms.terms_document import TermsDocument

STORE_ID = "store-test-0001"
IDENTITY_CHANNEL = "channel-key-kcp-identity"


@pytest.fixture
def identity_on(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "portone_api_secret", "test-secret", raising=False)
    monkeypatch.setattr(settings, "portone_store_id", STORE_ID, raising=False)
    monkeypatch.setattr(
        settings, "portone_identity_channel_key", f"  {IDENTITY_CHANNEL} ", raising=False
    )
    return settings


def _config(page: str) -> dict:
    match = re.search(r"var CONFIG = (\{.*?\});", page)
    assert match, "페이지에 CONFIG 가 없다"
    return json.loads(match.group(1))


async def test_page_opens_without_a_token_and_carries_the_channel(client, identity_on):
    response = await client.get("/api/v1/identity/app-verify")

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/html")
    assert response.headers["cache-control"] == "no-store"
    page = response.text
    assert "https://cdn.portone.io/v2/browser-sdk.js" in page
    assert "PortOne.requestIdentityVerification" in page
    # 채널 키는 앞뒤 공백을 걷어 싣는다. 시크릿은 절대 싣지 않는다.
    assert _config(page) == {
        "storeId": STORE_ID,
        "channelKey": IDENTITY_CHANNEL,
        "consentPath": "/api/v1/identity/app-verify/consent",
        "donePath": "/api/v1/identity/app-verify/done",
    }
    assert "test-secret" not in page


async def test_page_asks_for_the_required_consent_before_starting(client, identity_on):
    """동의는 인증 버튼 앞의 필수 체크 하나다. 체크 전에는 버튼이 꺼져 있다."""
    page = (await client.get("/api/v1/identity/app-verify")).text

    assert 'id="agree"' in page
    assert "(필수)" in page
    assert re.search(r'<button[^>]*id="start"[^>]*disabled', page)


async def test_page_shows_the_published_consent_document(client, db, identity_on):
    db.add(
        TermsDocument(
            doc_key="identity_privacy_consent",
            version=2,
            consent_version=1,
            title="본인확인 개인정보 수집·이용 동의",
            body="수집 항목: 이름 <script>alert(1)</script>",
            is_required=False,
            effective_at=date.today() - timedelta(days=1),
        )
    )
    await db.commit()

    page = (await client.get("/api/v1/identity/app-verify")).text

    assert "본인확인 개인정보 수집·이용 동의 보기" in page
    assert "수집 항목: 이름 &lt;script&gt;" in page
    assert "<script>alert(1)</script>" not in page


async def test_page_is_a_friendly_503_when_identity_channel_is_missing(client, monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "portone_api_secret", "test-secret", raising=False)
    monkeypatch.setattr(settings, "portone_identity_channel_key", "", raising=False)

    response = await client.get("/api/v1/identity/app-verify")

    assert response.status_code == 503
    assert response.headers["content-type"].startswith("text/html")
    assert "지금은 본인인증을 할 수 없어요" in response.text
    # 닫기는 앱이 가로채는 done 주소로 보낸다.
    assert "/api/v1/identity/app-verify/done?code=IDENTITY_UNAVAILABLE" in response.text
    assert "browser-sdk.js" not in response.text


async def test_page_is_503_when_portone_secret_is_missing(client, monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "portone_api_secret", "", raising=False)
    monkeypatch.setattr(
        settings, "portone_identity_channel_key", IDENTITY_CHANNEL, raising=False
    )

    response = await client.get("/api/v1/identity/app-verify")

    assert response.status_code == 503
    assert IDENTITY_CHANNEL not in response.text


@pytest.mark.parametrize("path", ["consent", "done"])
async def test_handoff_addresses_exist_for_when_the_app_does_not_intercept(client, path):
    """앱은 이 두 주소를 가로챈다. 가로채지 못한 옛 앱에서도 빈 오류 화면은 아니게."""
    response = await client.get(
        f"/api/v1/identity/app-verify/{path}",
        params={"identityVerificationId": "identity0123456789abcdef", "code": "X"},
    )

    assert response.status_code == 200
    assert "앱으로 돌아가는 중" in response.text
