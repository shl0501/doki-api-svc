from dataclasses import replace
from datetime import date
from pathlib import Path

import pytest

from app.config import Settings
from app.legal.documents_en import build_english_documents
from app.legal.documents_ja import build_japanese_documents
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
        "gemini_data_use_mode": "paid",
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
        "payment_terms",
        "payment_privacy_consent",
        "payment_third_party",
        "identity_privacy_consent",
    ]
    assert [document.doc_key for document in documents if document.is_required] == [
        "terms_of_service",
        "privacy_consent",
    ]
    combined = "\n".join(document.body for document in documents)
    assert "본 약관은 초안" not in combined
    assert "별도 동의 없이 이를 광고, 홍보 또는 AI 모델 학습 목적으로 이용하지 않습니다" in combined
    assert "Google LLC (Gemini Developer API" in combined
    assert "SpaceXAI LLC (Grok API" in combined
    assert "OpenAI, L.L.C. (API" in combined
    assert "만 18세 미만은 가입할 수 없습니다" in combined
    assert "Firebase Analytics" in combined
    assert "Firebase Analytics 수집도 운영 설정상 비활성화" not in combined
    assert "원본 마이크 음성은 전사 처리 후 회사가 저장하지 않으며" in combined
    assert "2026년 9월 15일" in combined


def test_english_global_documents_cover_service_payment_and_stt():
    documents = build_english_documents(_settings(), date(2026, 9, 15))

    assert len(documents) == 8
    assert {document.locale for document in documents} == {"en-US"}
    assert {document.jurisdiction for document in documents} == {"GLOBAL"}
    combined = "\n".join(document.body for document in documents)
    assert "generative AI" in combined
    assert "microphone audio is not stored" in combined
    assert "OpenAI, L.L.C." in combined
    assert "amount and currency" in combined
    assert "mandatory protections" in combined


def test_japanese_global_documents_cover_service_payment_and_stt():
    documents = build_japanese_documents(_settings(), date(2026, 9, 15))

    assert len(documents) == 8
    assert {document.locale for document in documents} == {"ja-JP"}
    assert {document.jurisdiction for document in documents} == {"GLOBAL"}
    assert [document.doc_key for document in documents if document.is_required] == [
        "terms_of_service",
        "privacy_consent",
    ]
    combined = "\n".join(document.body for document in documents)
    assert "生成AI" in combined
    assert "マイク原音声は文字起こし後" in combined
    assert "OpenAI, L.L.C." in combined
    assert "金額および通貨" in combined
    assert "居住国の消費者強行法規" in combined


def test_localized_seller_disclosure_omits_unknown_values_until_paid_sales():
    settings = _settings(
        legal_mail_order_registration_number="",
        legal_phone="",
        portone_api_secret="identity-only-secret",
        portone_store_id="identity-only-store",
    )

    english = build_english_documents(settings, date(2026, 9, 15))[0].body
    japanese = build_japanese_documents(settings, date(2026, 9, 15))[0].body

    assert "Mail-order business registration:" not in english
    assert "Telephone:" not in english
    assert "Paid products are not currently offered" in english
    assert "通信販売業届出番号：" not in japanese
    assert "電話番号：" not in japanese
    assert "現在、有料商品は販売していません" in japanese


def test_terms_cover_pg_card_payment_not_only_app_store():
    """결제가 App Store 인앱결제에서 PG 카드결제로 바뀌었다.

    약관이 예전처럼 Apple 절차만 말하면, 카드로 결제한 사람에게 안내할 환불 경로가
    문서에 없다. 두 경로가 **함께** 적혀 있어야 한다.
    """
    terms = build_documents(_settings(), date(2026, 9, 15))[0].body

    assert "전자지급결제대행사를 통해 신용·체크카드" in terms
    assert "App Store 결제 환불은 Apple의 환불 절차" in terms
    # 카드번호를 우리가 들고 있지 않다는 사실은 약관에 적힌 약속이다.
    # 빌링키 저장 방식을 바꾸려면 이 문장부터 봐야 한다.
    assert "결제수단 정보를 직접 저장하지 않습니다" in terms


def test_terms_state_the_refund_rule_the_code_actually_implements():
    """약관의 환불 규정과 코드의 동작이 어긋나면 안 된다.

    코드는 크레딧이 온전할 때만 셀프 취소를 허용하고(그 외 409), 환불 시 무상
    크레딧까지 함께 회수한다. 약관도 같은 말을 해야 한다.
    """
    terms = build_documents(_settings(), date(2026, 9, 15))[0].body

    assert "전혀 사용하지 않은 경우 전액을 환불합니다" in terms
    assert "일부 사용한 경우" in terms
    assert "무상·이벤트 크레딧을 포함해 회수됩니다" in terms


def test_terms_declare_credit_is_not_cashable():
    """환금성 상품 심사에서 PG 가 확인하는 지점이다."""
    terms = build_documents(_settings(), date(2026, 9, 15))[0].body

    assert "현금이나 다른 재화로 환급되지 않으며" in terms
    assert "양도·대여·매매할 수 없습니다" in terms


def test_seller_disclosure_appears_once_commerce_fields_are_filled():
    """유료 판매 전에는 '아직 안 판다'고 밝히고, 값이 차면 표시사항이 나온다."""
    filled = build_documents(_settings(), date(2026, 9, 15))[0].body
    assert "제2026-서울-0000호" in filled
    assert "유료 상품을 판매하지 않으며" not in filled

    blank = build_documents(
        _settings(
            legal_business_registration_number="",
            legal_mail_order_registration_number="",
            legal_address="",
            legal_phone="",
        ),
        date(2026, 9, 15),
    )[0].body
    assert "유료 상품을 판매하지 않으며" in blank


def test_documents_refuse_to_render_without_real_legal_identity():
    with pytest.raises(ValueError, match="LEGAL_COMPANY_NAME"):
        build_documents(_settings(legal_company_name=""), date(2026, 9, 15))


def test_publish_refuses_free_gemini_data_terms(tmp_path: Path):
    with pytest.raises(RuntimeError, match="무료 Gemini"):
        publish_legal_v2.publish(
            tmp_path / "terms",
            settings=_settings(gemini_data_use_mode="free"),
            effective_at=date(2026, 9, 15),
            dry_run=True,
        )


def test_publish_writes_frozen_files_and_is_idempotent(tmp_path: Path):
    effective_at = date(2026, 9, 15)
    settings = _settings()
    out = tmp_path / "terms"
    _seed_legacy(out)

    # dry-run 은 아무것도 쓰지 않는다.
    assert publish_legal_v2.publish(out, settings=settings, effective_at=effective_at, dry_run=True) == (24, 0)
    assert sorted(p.name for p in out.iterdir()) == ["privacy.v1.md"]
    assert parse_terms_file(out / "privacy.v1.md").retired_at is None

    assert publish_legal_v2.publish(out, settings=settings, effective_at=effective_at, dry_run=False) == (24, 0)
    docs = {doc.key: doc for doc in read_terms_dir(out)}
    expected_documents = (
        *build_documents(settings, effective_at),
        *build_english_documents(settings, effective_at),
        *build_japanese_documents(settings, effective_at),
    )
    assert len(docs) == 25  # legacy privacy + 한국어·영문·일문 각 8종
    for item in expected_documents:
        assert docs[(item.doc_key, item.version, item.locale, item.jurisdiction)] == TermsSeed(
            doc_key=item.doc_key,
            version=item.version,
            consent_version=2,
            title=item.title,
            body=item.body,
            is_required=item.is_required,
            effective_at=effective_at,
            retired_at=None,
            locale=item.locale,
            jurisdiction=item.jurisdiction,
        )
    assert docs[("privacy", 1, "ko-KR", "KR")] == _legacy_privacy(retired_at=effective_at)
    assert b"\r" not in (out / "terms_of_service.v2.md").read_bytes()

    # 같은 입력으로 다시 돌리면 아무것도 바뀌지 않는다.
    assert publish_legal_v2.publish(out, settings=settings, effective_at=effective_at, dry_run=False) == (0, 24)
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

    assert publish_legal_v2.publish(out, settings=_settings(), effective_at=effective_at, dry_run=False) == (0, 24)
    assert parse_terms_file(path) == retired


def test_publish_refuses_placeholder_identity_unless_confirmed(tmp_path: Path):
    defaults = Settings(_env_file=None, gemini_data_use_mode="paid")
    out = tmp_path / "terms"

    with pytest.raises(RuntimeError, match="LEGAL_COMPANY_NAME"):
        publish_legal_v2.publish(out, settings=defaults, effective_at=date(2026, 9, 15), dry_run=True)
    assert publish_legal_v2.publish(
        out,
        settings=defaults,
        effective_at=date(2026, 9, 15),
        dry_run=True,
        allow_placeholder_identity=True,
    ) == (24, 0)
    assert publish_legal_v2.placeholder_identity_fields(_settings()) == ()
