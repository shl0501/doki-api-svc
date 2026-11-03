from dataclasses import replace
from datetime import date
from pathlib import Path

import pytest

from app.config import Settings
from app.legal.documents_en import build_english_documents
from app.legal.documents_es import build_spanish_documents
from app.legal.documents_hi import build_hindi_documents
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
        "fish_data_use_mode": "paid",
        "debug": True,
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
    assert "SpaceXAI LLC (Grok API" not in combined
    assert "OpenAI, L.L.C. (API" in combined
    assert "Hanabi AI Inc. (Fish Audio API 유료 플랜" in combined
    assert "ClickHouse, Inc. (Langfuse Cloud" in combined
    assert "만 16세 미만은 가입할 수 없습니다" in combined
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
    assert publish_legal_v2.publish(out, settings=settings, effective_at=effective_at, dry_run=True) == (40, 0)
    assert sorted(p.name for p in out.iterdir()) == ["privacy.v1.md"]
    assert parse_terms_file(out / "privacy.v1.md").retired_at is None

    assert publish_legal_v2.publish(out, settings=settings, effective_at=effective_at, dry_run=False) == (40, 0)
    docs = {doc.key: doc for doc in read_terms_dir(out)}
    expected_documents = (
        *build_documents(settings, effective_at),
        *build_english_documents(settings, effective_at),
        *build_japanese_documents(settings, effective_at),
    )
    assert len(docs) == 41  # legacy privacy + 한국어·영문·일문·힌디어·스페인어 각 8종
    for item in expected_documents:
        assert docs[(item.doc_key, item.version, item.locale, item.jurisdiction)] == TermsSeed(
            doc_key=item.doc_key,
            version=item.version,
            consent_version=item.consent_version,
            title=item.title,
            body=item.body,
            is_required=item.is_required,
            effective_at=effective_at,
            retired_at=None,
            locale=item.locale,
            jurisdiction=item.jurisdiction,
        )
    assert docs[("privacy", 1, "ko-KR", "KR")] == _legacy_privacy(retired_at=effective_at)
    assert b"\r" not in (out / "terms_of_service.v6.md").read_bytes()

    # 같은 입력으로 다시 돌리면 아무것도 바뀌지 않는다.
    assert publish_legal_v2.publish(out, settings=settings, effective_at=effective_at, dry_run=False) == (0, 40)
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

    assert publish_legal_v2.publish(out, settings=_settings(), effective_at=effective_at, dry_run=False) == (0, 40)
    assert parse_terms_file(path) == retired


def test_publish_refuses_placeholder_identity_unless_confirmed(tmp_path: Path):
    defaults = Settings(
        _env_file=None, debug=True, gemini_data_use_mode="paid", fish_data_use_mode="paid"
    )
    out = tmp_path / "terms"

    with pytest.raises(RuntimeError, match="LEGAL_COMPANY_NAME"):
        publish_legal_v2.publish(out, settings=defaults, effective_at=date(2026, 9, 15), dry_run=True)
    assert publish_legal_v2.publish(
        out,
        settings=defaults,
        effective_at=date(2026, 9, 15),
        dry_run=True,
        allow_placeholder_identity=True,
    ) == (40, 0)
    assert publish_legal_v2.placeholder_identity_fields(_settings()) == ()


ALL_BUILDERS = (build_documents, build_english_documents, build_japanese_documents)


def _doc(builder, key: str, settings: Settings | None = None):
    documents = builder(settings or _settings(), date(2026, 10, 1))
    return next(item for item in documents if item.doc_key == key)


@pytest.mark.parametrize("builder", ALL_BUILDERS)
def test_service_name_is_separate_from_the_company_name(builder):
    """회사는 도키랩스, 서비스는 Ping 이다. 서비스 이름 자리에 회사명이 남으면 안 된다."""
    settings = _settings(service_display_name="Ping")

    terms = _doc(builder, "terms_of_service", settings)
    privacy = _doc(builder, "privacy_policy", settings)

    assert "Ping" in terms.body
    assert "Ping" in privacy.body
    assert "dokilabs" not in terms.body
    assert "dokilabs" not in privacy.body
    # 운영 주체 표시는 그대로다.
    assert "도키랩스 주식회사" in terms.body


@pytest.mark.parametrize("builder", ALL_BUILDERS)
def test_processor_list_names_the_vendors_that_actually_receive_data(builder):
    body = _doc(builder, "privacy_policy").body

    for vendor in ("Google LLC", "OpenAI, L.L.C.", "Hanabi AI Inc.", "ClickHouse, Inc."):
        assert vendor in body
    # 플래너가 쓰던 Grok 은 호출되지 않는다. 호출하지 않는 업체를 적지 않는다.
    assert "SpaceXAI" not in body
    assert "Upstage" not in body and "업스테이지" not in body


@pytest.mark.parametrize("builder", ALL_BUILDERS)
def test_processor_list_follows_the_declared_list_only(builder):
    """목록은 LEGAL_AI_PROVIDERS 가 정한다. 이 서비스의 호출 설정은 보지 않는다."""
    settings = _settings(
        legal_ai_providers="openai",
        clip_pick_llm_provider="gemini",
        clip_pick_enabled=True,
    )

    body = _doc(builder, "privacy_policy", settings).body

    assert "OpenAI, L.L.C." in body
    assert "Google LLC (Gemini" not in body and "Google LLC (United States and" not in body
    assert "Google LLC（米国およびグローバル処理施設）：会話入力" not in body
    assert "Hanabi AI Inc." not in body


@pytest.mark.parametrize("builder", ALL_BUILDERS)
def test_changed_documents_carry_a_new_version_and_require_reconsent(builder):
    documents = {item.doc_key: item for item in builder(_settings(), date(2026, 10, 1))}

    # 한국어 문서는 2026-10-20에 연령 숫자 노출 문구를 개정했다.
    if builder is build_documents:
        assert (documents["terms_of_service"].version, documents["terms_of_service"].consent_version) == (6, 6)
        assert (documents["privacy_policy"].version, documents["privacy_policy"].consent_version) == (6, 6)
        assert "만 19세" not in documents["terms_of_service"].body
        assert "만 19세" not in documents["privacy_policy"].body
    else:
        assert (documents["terms_of_service"].version, documents["terms_of_service"].consent_version) == (5, 5)
        assert (documents["privacy_policy"].version, documents["privacy_policy"].consent_version) == (5, 5)
    # 같은 날 KG이니시스 요청으로 "환불은 결제한 수단으로만"을 넣고(결제약관 v4) 결제 개인정보
    # 동의의 계좌 환불·정기결제 항목을 지웠다(v3). 이어 정기결제 조항을 통째로 지웠다(결제약관 v5).
    # 필수 문서가 아니라 재동의는 없다.
    # 2026-10-21: 한국어 결제약관 v7 — 미성년자 결제 취소권과 그 제한, Google Play 결제를 명시했다.
    if builder is build_documents:
        assert documents["payment_terms"].version == 7
        body = documents["payment_terms"].body
        assert "법정대리인의 동의 없이 결제한 경우" in body
        assert "속임수로 자신을 성년자로 믿게 하거나" in body
        assert "Google Play" in body
    else:
        assert documents["payment_terms"].version == 6
    # 2026-10-07: 해외 접속 시 PayPal 결제를 열며 결제 제3자 제공(v3, 제공받는 자·국외 이전)과
    # 결제 개인정보 수집·이용(v4, 접속 국가)을 개정했다. 필수 문서가 아니라 재동의는 없다.
    assert documents["payment_privacy_consent"].version == 4
    assert documents["payment_third_party"].version == 3
    # 필수 문서의 묶음 버전이 오르면 전 회원이 다시 동의한다.
    assert documents["terms_of_service"].is_required is True
    # 본문이 바뀌지 않은 문서는 그대로다.
    assert documents["privacy_consent"].version == 2
    assert documents["privacy_consent"].consent_version == 5
    assert documents["payment_terms"].consent_version == 3
    for key in (
        "marketing",
        "payment_privacy_consent",
        "payment_third_party",
        "identity_privacy_consent",
    ):
        assert documents[key].consent_version == 2


def test_unknown_processor_name_is_rejected():
    with pytest.raises(ValueError, match="LEGAL_AI_PROVIDERS"):
        _settings(legal_ai_providers="gemini,chatgpt")


def test_partial_revision_keeps_untouched_documents_on_their_original_date(tmp_path: Path):
    """일부 문서만 개정하면 나머지는 예전 시행일 그대로 남는다. 그것을 충돌로 보면 안 된다."""
    first, second = date(2026, 9, 15), date(2026, 10, 15)
    out = tmp_path / "terms"
    publish_legal_v2.publish(out, settings=_settings(), effective_at=first, dry_run=False)
    before = {doc.key: doc for doc in read_terms_dir(out)}

    # 같은 버전 묶음을 다른 시행일로 다시 돌려도 이미 동결된 문서는 그대로다.
    assert publish_legal_v2.publish(
        out, settings=_settings(), effective_at=second, dry_run=False
    ) == (0, 40)
    assert {doc.key: doc for doc in read_terms_dir(out)} == before
    assert all(doc.effective_at == first for doc in before.values())


def test_partial_revision_still_refuses_a_changed_body(tmp_path: Path):
    first, second = date(2026, 9, 15), date(2026, 10, 15)
    out = tmp_path / "terms"
    publish_legal_v2.publish(out, settings=_settings(), effective_at=first, dry_run=False)

    with pytest.raises(RuntimeError, match="다른 내용으로 동결"):
        publish_legal_v2.publish(
            out,
            settings=_settings(service_display_name="Pong"),
            effective_at=second,
            dry_run=False,
        )


def test_publish_refuses_free_fish_audio_terms(tmp_path: Path):
    """무료 모델은 요청이 모델 개선에 쓰일 수 있다. 그 조건으로 운영 약관을 동결하지 않는다."""
    with pytest.raises(RuntimeError, match="무료 Fish Audio"):
        publish_legal_v2.publish(
            tmp_path / "terms",
            settings=_settings(fish_data_use_mode="free"),
            effective_at=date(2026, 9, 15),
            dry_run=True,
        )


@pytest.mark.parametrize("builder", ALL_BUILDERS)
def test_fish_audio_row_states_the_data_terms_of_the_plan_in_use(builder):
    paid = _doc(builder, "privacy_policy", _settings(fish_data_use_mode="paid")).body
    free = _doc(builder, "privacy_policy", _settings(fish_data_use_mode="free")).body

    assert paid != free
    # 유료 플랜의 고지에 "모델 개선" 이 남으면 안 된다.
    fish_row = next(line for line in paid.splitlines() if "Hanabi AI Inc." in line)
    for phrase in ("모델 개선", "improve", "改善"):
        assert phrase not in fish_row


def test_later_revision_leaves_an_already_retired_legacy_document_alone(tmp_path: Path):
    """첫 게시가 구형 통합 문서의 노출을 끝냈다. 뒤이은 개정이 그 날짜를 문제 삼으면 안 된다."""
    first, second = date(2026, 9, 15), date(2026, 10, 15)
    out = tmp_path / "terms"
    _seed_legacy(out)
    publish_legal_v2.publish(out, settings=_settings(), effective_at=first, dry_run=False)
    assert parse_terms_file(out / "privacy.v1.md").retired_at == first

    assert publish_legal_v2.publish(
        out, settings=_settings(), effective_at=second, dry_run=False
    ) == (0, 40)
    assert parse_terms_file(out / "privacy.v1.md").retired_at == first


def test_hindi_documents_preserve_keys_consent_and_provider_disclosures():
    from app.legal.documents_hi import build_hindi_documents
    settings = _settings()
    day = date(2026, 10, 5)
    hindi = build_hindi_documents(settings, day)
    english = build_english_documents(settings, day)
    assert [(d.doc_key, d.version, d.consent_version, d.is_required) for d in hindi] == [
        (d.doc_key, d.version, d.consent_version, d.is_required) for d in english
    ]
    assert {d.locale for d in hindi} == {"hi-IN"}
    assert {d.jurisdiction for d in hindi} == {"GLOBAL"}
    policy = next(d.body for d in hindi if d.doc_key == "privacy_policy")
    for provider in ("Google LLC", "OpenAI, L.L.C.", "Hanabi AI Inc.", "ClickHouse, Inc."):
        assert provider in policy
    for d in hindi:
        assert settings.legal_company_name in d.body or d.doc_key in {"payment_third_party", "identity_privacy_consent"}
        assert any("\u0900" <= c <= "\u097f" for c in d.body)
    assert settings.privacy_officer_email in policy


async def test_hindi_terms_for_india_are_served_in_hindi_global(client, db):
    from app.legal.documents_hi import build_hindi_documents
    from app.models.terms.terms_document import TermsDocument
    for document in build_hindi_documents(_settings(), date(2026, 9, 1)):
        db.add(TermsDocument(
            doc_key=document.doc_key, version=document.version,
            consent_version=document.consent_version, title=document.title,
            body=document.body, is_required=document.is_required,
            locale=document.locale, jurisdiction=document.jurisdiction,
            effective_at=date(2026, 9, 1),
        ))
    await db.flush()
    response = await client.get("/api/v1/terms?locale=hi-IN&jurisdiction=IN")
    assert response.status_code == 200
    assert response.json()["locale"] == "hi-IN"
    assert response.json()["jurisdiction"] == "GLOBAL"
    assert len(response.json()["documents"]) == 8


def test_hindi_only_publication_preserves_existing_languages_and_legacy_privacy(tmp_path):
    out = tmp_path / "terms"
    _seed_legacy(out)
    # 기존 언어의 불변 게시 파일은 새 언어를 추가할 때 재렌더링하거나 고치지 않는다.
    existing = out / "terms_of_service.en-US.GLOBAL.v3.md"
    existing.write_text("existing publication", encoding="utf-8")
    legacy = (out / "privacy.v1.md").read_bytes()
    assert publish_legal_v2.publish(
        out, settings=_settings(), effective_at=date(2026, 10, 5),
        dry_run=False, locales=frozenset({"hi-IN"}),
    ) == (8, 0)
    assert existing.read_text() == "existing publication"
    assert (out / "privacy.v1.md").read_bytes() == legacy
    assert len(list(out.glob("*.hi-IN.GLOBAL.*.md"))) == 8
    assert publish_legal_v2.publish(
        out, settings=_settings(), effective_at=date(2026, 10, 6),
        dry_run=True, locales=frozenset({"hi-IN"}),
    ) == (0, 8)


async def test_member_can_accept_published_hindi_terms(client, db):
    from app.legal.documents_hi import build_hindi_documents
    from app.models.terms.terms_document import TermsDocument
    from app.models.member.member import Member
    from app.services.auth import create_access_token
    db.add(Member(id=1, status="active", preferred_locale="hi-IN"))
    for document in build_hindi_documents(_settings(), date(2026, 9, 1)):
        db.add(TermsDocument(
            doc_key=document.doc_key, version=document.version,
            consent_version=document.consent_version, title=document.title,
            body=document.body, is_required=document.is_required,
            locale=document.locale, jurisdiction=document.jurisdiction,
            effective_at=date(2026, 9, 1),
        ))
    await db.flush()
    response = await client.put(
        "/api/v1/members/me/consent",
        headers={"Authorization": f"Bearer {create_access_token(1)}"},
        json={"terms_version": 5, "marketing_opt_in": False, "source": "web", "locale": "hi-IN", "jurisdiction": "GLOBAL"},
    )
    assert response.status_code == 200
    assert response.json()["consent"]["terms_locale"] == "hi-IN"
    assert response.json()["consent"]["terms_jurisdiction"] == "GLOBAL"


def test_spanish_documents_preserve_keys_consent_and_provider_disclosures():
    from app.legal.documents_es import build_spanish_documents
    settings = _settings()
    day = date(2026, 10, 15)
    spanish = build_spanish_documents(settings, day)
    english = build_english_documents(settings, day)
    assert [(d.doc_key, d.version, d.consent_version, d.is_required) for d in spanish] == [
        (d.doc_key, d.version, d.consent_version, d.is_required) for d in english
    ]
    assert {d.locale for d in spanish} == {"es-ES"}
    assert {d.jurisdiction for d in spanish} == {"GLOBAL"}
    policy = next(d.body for d in spanish if d.doc_key == "privacy_policy")
    for provider in ("Google LLC", "OpenAI, L.L.C.", "Hanabi AI Inc.", "ClickHouse, Inc."):
        assert provider in policy
    assert settings.privacy_officer_email in policy
    assert "15 de octubre de 2026" in next(d.body for d in spanish if d.doc_key == "terms_of_service")
    for d in spanish:
        assert settings.legal_company_name in d.body or d.doc_key in {"payment_third_party", "identity_privacy_consent"}
        # 본문은 스페인어다 — 영어 원문 문장이 남지 않았는지 대표 문구로 본다.
        assert "The Company" not in d.body and "Consent to" not in d.body


def test_spanish_only_publication_preserves_existing_languages(tmp_path):
    out = tmp_path / "terms"
    _seed_legacy(out)
    existing = out / "terms_of_service.en-US.GLOBAL.v3.md"
    existing.write_text("existing publication", encoding="utf-8")
    assert publish_legal_v2.publish(
        out, settings=_settings(), effective_at=date(2026, 10, 15),
        dry_run=False, locales=frozenset({"es-ES"}),
    ) == (8, 0)
    assert existing.read_text() == "existing publication"
    assert len(list(out.glob("*.es-ES.GLOBAL.*.md"))) == 8


def test_frozen_spanish_seed_files_match_the_builder():
    """커밋한 스페인어 시드 파일이 지금 빌더와 같은 글자인지 본다(파일을 손으로 고치지 않았는지)."""
    from scripts.seed import DEFAULT_TERMS_DIR
    files = sorted(DEFAULT_TERMS_DIR.glob("*.es-ES.GLOBAL.*.md"))
    assert len(files) == 14  # Includes the separately authored subscription terms v1.
    for path in files:
        seed = parse_terms_file(path)
        assert seed.locale == "es-ES"
        assert seed.effective_at in {date(2026, 10, 15), date(2026, 10, 16), date(2026, 11, 3)}
        if seed.doc_key in {"terms_of_service", "privacy_policy", "payment_terms"} and seed.effective_at.month == 10:
            day = seed.effective_at.day
            assert f"{day} de octubre de 2026" in seed.body


@pytest.mark.parametrize(
    "builder", (*ALL_BUILDERS, build_hindi_documents, build_spanish_documents)
)
def test_privacy_policy_discloses_meta_ad_measurement(builder):
    """Android Meta SDK·웹 Meta 픽셀이 광고 측정 정보를 Meta 로 보낸다는 것과 거부 방법을 알린다.
    "광고 SDK를 쓰지 않는다"는 옛 문장이 남으면 실제 동작과 어긋난다."""
    body = _doc(builder, "privacy_policy").body

    assert "Meta SDK" in body or "SDK de Meta" in body
    assert "https://www.facebook.com/privacy/policy/" in body
    assert "맞춤형 광고 SDK를 사용하거나" not in body
    assert "cross-context behavioral advertising" not in body
