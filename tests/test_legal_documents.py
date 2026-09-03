from datetime import date

import pytest
from sqlalchemy import func, select

from app.config import Settings
from app.legal.documents_v2 import build_documents
from app.models.terms.terms_document import TermsDocument
from scripts import publish_legal_v2


def _settings(**overrides) -> Settings:
    values = {
        "legal_company_name": "도키랩스 주식회사",
        "legal_representative_name": "대표자",
        "legal_business_registration_number": "000-00-00000",
        "legal_mail_order_registration_number": "제2026-서울-0000호",
        "legal_address": "서울특별시 테스트로 1",
        "legal_phone": "02-0000-0000",
        "legal_support_email": "support@example.com",
        "privacy_officer_name": "개인정보 담당자",
        "privacy_officer_email": "privacy@example.com",
    }
    values.update(overrides)
    return Settings(_env_file=None, **values)


def test_documents_are_split_and_remove_unconsented_secondary_use():
    documents = build_documents(_settings(), date(2026, 9, 15))

    assert [document.doc_key for document in documents] == [
        "terms_of_service",
        "privacy_policy",
        "privacy_consent",
        "marketing",
    ]
    assert [document.doc_key for document in documents if document.is_required] == [
        "terms_of_service",
        "privacy_consent",
    ]
    combined = "\n".join(document.body for document in documents)
    assert "본 약관은 초안" not in combined
    assert "별도 동의 없이 이를 광고, 홍보 또는 AI 모델 학습 목적으로 이용하지 않습니다" in combined
    assert "Google LLC (Gemini API" in combined
    assert "SpaceXAI LLC (Grok API" in combined
    assert "OpenAI, L.L.C. (API" in combined


def test_documents_refuse_to_render_without_real_legal_identity():
    with pytest.raises(ValueError, match="LEGAL_COMPANY_NAME"):
        build_documents(_settings(legal_company_name=""), date(2026, 9, 15))


async def test_publish_is_dry_run_by_default_and_idempotent_when_confirmed(
    db, monkeypatch
):
    effective_at = date(2026, 9, 15)
    settings = _settings()
    monkeypatch.setattr(publish_legal_v2, "get_settings", lambda: settings)
    db.add(
        TermsDocument(
            doc_key="privacy",
            version=1,
            consent_version=1,
            title="기존 통합 문서",
            body="historical body",
            is_required=True,
            effective_at=date(2026, 9, 1),
        )
    )
    await db.commit()

    assert await publish_legal_v2.publish(
        db, effective_at=effective_at, confirm=False
    ) == (4, 0)
    assert await db.scalar(select(func.count(TermsDocument.id))) == 1
    legacy = await db.scalar(
        select(TermsDocument).where(TermsDocument.doc_key == "privacy")
    )
    assert legacy is not None and legacy.retired_at is None

    assert await publish_legal_v2.publish(
        db, effective_at=effective_at, confirm=True
    ) == (4, 0)
    assert await db.scalar(select(func.count(TermsDocument.id))) == 5
    db.expire_all()
    legacy = await db.scalar(
        select(TermsDocument).where(TermsDocument.doc_key == "privacy")
    )
    assert legacy is not None and legacy.retired_at == effective_at

    assert await publish_legal_v2.publish(
        db, effective_at=effective_at, confirm=True
    ) == (0, 4)
    assert await db.scalar(select(func.count(TermsDocument.id))) == 5
