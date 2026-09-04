from dataclasses import replace
from datetime import date
from pathlib import Path

import pytest

from app.config import Settings
from app.legal.documents_v2 import build_documents
from scripts import publish_legal_v2
from scripts.seed import TermsSeed, parse_terms_file, read_terms_dir, render_terms_file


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


def _legacy_privacy(retired_at: date | None = None) -> TermsSeed:
    return TermsSeed(
        doc_key="privacy",
        version=1,
        consent_version=1,
        title="기존 통합 문서",
        body="historical body",
        is_required=True,
        effective_at=date(2026, 9, 1),
        retired_at=retired_at,
    )


def _seed_legacy(out_dir: Path, retired_at: date | None = None) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "privacy.v1.md").write_bytes(render_terms_file(_legacy_privacy(retired_at)).encode("utf-8"))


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
    assert "2026년 9월 15일" in combined


def test_documents_refuse_to_render_without_real_legal_identity():
    with pytest.raises(ValueError, match="LEGAL_COMPANY_NAME"):
        build_documents(_settings(legal_company_name=""), date(2026, 9, 15))


def test_publish_writes_frozen_files_and_is_idempotent(tmp_path: Path):
    effective_at = date(2026, 9, 15)
    settings = _settings()
    out = tmp_path / "terms"
    _seed_legacy(out)

    # dry-run 은 아무것도 쓰지 않는다.
    assert publish_legal_v2.publish(out, settings=settings, effective_at=effective_at, dry_run=True) == (4, 0)
    assert sorted(p.name for p in out.iterdir()) == ["privacy.v1.md"]
    assert parse_terms_file(out / "privacy.v1.md").retired_at is None

    assert publish_legal_v2.publish(out, settings=settings, effective_at=effective_at, dry_run=False) == (4, 0)
    docs = {doc.key: doc for doc in read_terms_dir(out)}
    assert set(docs) == {
        ("privacy", 1),
        ("terms_of_service", 2),
        ("privacy_policy", 1),
        ("privacy_consent", 1),
        ("marketing", 2),
    }
    for item in build_documents(settings, effective_at):
        assert docs[(item.doc_key, item.version)] == TermsSeed(
            doc_key=item.doc_key,
            version=item.version,
            consent_version=2,
            title=item.title,
            body=item.body,
            is_required=item.is_required,
            effective_at=effective_at,
            retired_at=None,
        )
    assert docs[("privacy", 1)] == _legacy_privacy(retired_at=effective_at)
    assert b"\r" not in (out / "terms_of_service.v2.md").read_bytes()

    # 같은 입력으로 다시 돌리면 아무것도 바뀌지 않는다.
    assert publish_legal_v2.publish(out, settings=settings, effective_at=effective_at, dry_run=False) == (0, 4)
    assert {doc.key: doc for doc in read_terms_dir(out)} == docs


def test_publish_refuses_to_change_a_frozen_version(tmp_path: Path):
    effective_at = date(2026, 9, 15)
    out = tmp_path / "terms"
    publish_legal_v2.publish(out, settings=_settings(), effective_at=effective_at, dry_run=False)
    before = {doc.key: doc for doc in read_terms_dir(out)}

    with pytest.raises(RuntimeError, match="다른 내용으로 동결"):
        publish_legal_v2.publish(
            out,
            settings=_settings(privacy_officer_email="other@example.com"),
            effective_at=effective_at,
            dry_run=False,
        )
    assert {doc.key: doc for doc in read_terms_dir(out)} == before


def test_publish_refuses_conflicting_legacy_retirement(tmp_path: Path):
    out = tmp_path / "terms"
    _seed_legacy(out, retired_at=date(2026, 9, 10))

    with pytest.raises(RuntimeError, match="retired_at"):
        publish_legal_v2.publish(out, settings=_settings(), effective_at=date(2026, 9, 15), dry_run=False)
    assert sorted(p.name for p in out.iterdir()) == ["privacy.v1.md"]


def test_publish_tolerates_a_later_retirement_of_its_own_output(tmp_path: Path):
    effective_at = date(2026, 9, 15)
    out = tmp_path / "terms"
    publish_legal_v2.publish(out, settings=_settings(), effective_at=effective_at, dry_run=False)
    path = out / "marketing.v2.md"
    retired = replace(parse_terms_file(path), retired_at=date(2026, 12, 1))
    path.write_bytes(render_terms_file(retired).encode("utf-8"))

    assert publish_legal_v2.publish(out, settings=_settings(), effective_at=effective_at, dry_run=False) == (0, 4)
    assert parse_terms_file(path) == retired


def test_publish_refuses_placeholder_identity_unless_confirmed(tmp_path: Path):
    defaults = Settings(_env_file=None)
    out = tmp_path / "terms"

    with pytest.raises(RuntimeError, match="LEGAL_COMPANY_NAME"):
        publish_legal_v2.publish(out, settings=defaults, effective_at=date(2026, 9, 15), dry_run=True)
    assert publish_legal_v2.publish(
        out,
        settings=defaults,
        effective_at=date(2026, 9, 15),
        dry_run=True,
        allow_placeholder_identity=True,
    ) == (4, 0)
    assert publish_legal_v2.placeholder_identity_fields(_settings()) == ()
