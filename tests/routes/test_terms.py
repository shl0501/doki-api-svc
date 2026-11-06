from datetime import date, timedelta

from sqlalchemy import func, select

from app.config import get_settings
from app.models.member.member import Member
from app.models.member.member_consent import MemberConsent
from app.models.terms.terms_document import TermsDocument
from app.services.auth import create_access_token


def _auth(member_id: int = 1) -> dict[str, str]:
    return {"Authorization": f"Bearer {create_access_token(member_id)}"}


async def test_terms_are_public_and_empty_db_uses_configured_version(client):
    response = await client.get("/api/v1/terms")

    assert response.status_code == 200
    assert response.json() == {
        "consent_version": get_settings().terms_consent_version,
        "locale": "ko-KR",
        "jurisdiction": "KR",
        "documents": [],
    }


async def test_terms_returns_latest_effective_version_per_document(client, db):
    today = date.today()
    db.add_all(
        [
            TermsDocument(
                doc_key="terms_of_service",
                version=1,
                consent_version=1,
                title="이용약관 v1",
                body="old",
                is_required=True,
                effective_at=today - timedelta(days=2),
            ),
            TermsDocument(
                doc_key="terms_of_service",
                version=2,
                consent_version=3,
                title="이용약관 v2",
                body="current",
                is_required=True,
                effective_at=today,
            ),
            TermsDocument(
                doc_key="privacy",
                version=1,
                consent_version=1,
                title="개인정보 처리방침",
                body="privacy",
                is_required=True,
                effective_at=today - timedelta(days=1),
            ),
            TermsDocument(
                doc_key="marketing",
                version=1,
                consent_version=1,
                title="마케팅 동의",
                body="optional",
                is_required=False,
                effective_at=today,
            ),
            TermsDocument(
                doc_key="terms_of_service",
                version=3,
                consent_version=4,
                title="미래 이용약관",
                body="future",
                is_required=True,
                effective_at=today + timedelta(days=1),
            ),
        ]
    )
    await db.commit()

    response = await client.get("/api/v1/terms")

    assert response.status_code == 200
    payload = response.json()
    assert payload["consent_version"] == 3
    assert [(item["doc_key"], item["version"]) for item in payload["documents"]] == [
        ("terms_of_service", 2),
        ("privacy", 1),
        ("marketing", 1),
    ]
    assert all(item["title"] != "미래 이용약관" for item in payload["documents"])


async def test_terms_hides_retired_document_without_deleting_history(client, db):
    today = date.today()
    legacy = TermsDocument(
        doc_key="privacy",
        version=1,
        consent_version=1,
        title="통합 문서",
        body="historical body",
        is_required=True,
        effective_at=today - timedelta(days=2),
        retired_at=today,
    )
    current = TermsDocument(
        doc_key="privacy_policy",
        version=1,
        consent_version=2,
        title="개인정보처리방침",
        body="current body",
        is_required=False,
        effective_at=today,
    )
    db.add_all([legacy, current])
    await db.commit()

    response = await client.get("/api/v1/terms")

    assert response.status_code == 200
    assert [item["doc_key"] for item in response.json()["documents"]] == [
        "privacy_policy"
    ]
    assert await db.scalar(
        select(func.count(TermsDocument.id)).where(TermsDocument.doc_key == "privacy")
    ) == 1


async def test_terms_uses_global_english_then_falls_back_to_korean(client, db):
    today = date.today()
    db.add_all(
        [
            TermsDocument(
                doc_key="terms_of_service",
                version=2,
                consent_version=2,
                locale="ko-KR",
                jurisdiction="KR",
                title="서비스 이용약관",
                body="한국어",
                is_required=True,
                effective_at=today,
            ),
            TermsDocument(
                doc_key="terms_of_service",
                version=2,
                consent_version=2,
                locale="en-US",
                jurisdiction="GLOBAL",
                title="Terms of Service",
                body="English",
                is_required=True,
                effective_at=today,
            ),
            TermsDocument(
                doc_key="terms_of_service",
                version=2,
                consent_version=2,
                locale="ja-JP",
                jurisdiction="GLOBAL",
                title="利用規約",
                body="日本語",
                is_required=True,
                effective_at=today,
            ),
        ]
    )
    await db.commit()

    english = await client.get("/api/v1/terms?locale=en-US&jurisdiction=US")
    assert english.status_code == 200
    assert english.json()["locale"] == "en-US"
    assert english.json()["jurisdiction"] == "GLOBAL"
    assert english.json()["documents"][0]["body"] == "English"

    japanese = await client.get("/api/v1/terms?locale=ja-JP&jurisdiction=JP")
    assert japanese.status_code == 200
    assert japanese.json()["locale"] == "ja-JP"
    assert japanese.json()["jurisdiction"] == "GLOBAL"
    assert japanese.json()["documents"][0]["body"] == "日本語"

    fallback = await client.get("/api/v1/terms?locale=fr-FR&jurisdiction=FR")
    assert fallback.status_code == 200
    assert fallback.json()["locale"] == "ko-KR"
    assert fallback.json()["jurisdiction"] == "KR"
    assert fallback.json()["documents"][0]["body"] == "한국어"

    # 지원하는 언어인데 문서가 아직 없으면(홍콩 광둥어) 한국어보다 영어 GLOBAL 이 먼저다.
    hong_kong = await client.get("/api/v1/terms?locale=zh-HK&jurisdiction=HK")
    assert hong_kong.status_code == 200
    assert hong_kong.json()["locale"] == "en-US"
    assert hong_kong.json()["jurisdiction"] == "GLOBAL"
    assert hong_kong.json()["documents"][0]["body"] == "English"


async def test_consent_rejects_version_older_than_db_document(client, db):
    db.add(Member(id=1, status="active", email="terms@test.local"))
    db.add(
        TermsDocument(
            doc_key="terms_of_service",
            version=2,
            consent_version=2,
            title="이용약관 v2",
            body="current",
            is_required=True,
            effective_at=date.today(),
        )
    )
    await db.commit()

    stale = await client.put(
        "/api/v1/members/me/consent",
        headers=_auth(),
        json={"terms_version": 1, "marketing_opt_in": False, "source": "ios"},
    )
    assert stale.status_code == 409
    assert await db.scalar(select(func.count(MemberConsent.id))) == 0

    current = await client.put(
        "/api/v1/members/me/consent",
        headers=_auth(),
        json={"terms_version": 2, "marketing_opt_in": False, "source": "ios"},
    )
    assert current.status_code == 200
    assert current.json()["current_version"] == 2


async def test_legal_page_renders_latest_document_as_plain_html(client, db):
    # 스토어 검사기는 스크립트를 돌리지 않는다 — 서버가 그린 HTML 에 최신 본문이 들어 있어야 한다.
    today = date.today()
    db.add_all([
        TermsDocument(doc_key="terms_of_service", version=1, consent_version=1, title="이용약관 v1",
                      body="old", is_required=True, effective_at=today - timedelta(days=2)),
        TermsDocument(doc_key="terms_of_service", version=2, consent_version=2, title="이용약관",
                      body="제1조 (목적)\n<b>회사</b>\n\n## 환불", is_required=True, effective_at=today),
    ])
    await db.flush()

    response = await client.get("/api/v1/legal/terms")

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/html")
    page = response.text
    assert "<h1>이용약관</h1>" in page and "v2" in page
    assert "제1조 (목적)<br>&lt;b&gt;회사&lt;/b&gt;" in page  # 본문은 이스케이프한다
    assert "<h2>환불</h2>" in page and "old" not in page
    assert (await client.get("/api/v1/legal/privacy")).status_code == 404  # 게시된 문서가 없다
    assert (await client.get("/api/v1/legal/unknown")).status_code == 404
