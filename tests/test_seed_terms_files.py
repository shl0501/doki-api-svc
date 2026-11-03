"""authored 약관 시드(data/seed/terms/*.md)와 그 로더의 계약.

약관은 DB 스냅샷 번들이 아니라 레포에 작성된 버전별 파일이 정본이다. 로더는
(doc_key, version) 기준으로 없는 것만 넣고, 있는 것은 내용이 같은지만 확인하며,
절대 지우지 않는다 — 회원이 동의한 본문이 법적 증빙이기 때문이다.
"""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401 — registers all models with Base
from app.db.base import Base
from app.models.terms.terms_document import TermsDocument
from scripts.seed import (
    DEFAULT_TERMS_DIR,
    SEED_TABLES,
    TERMS_TABLE,
    TermsSeed,
    TermsSeedError,
    load_terms,
    parse_terms_file,
    parse_terms_text,
    read_terms_dir,
    render_terms_file,
)


@pytest.fixture
def conn():
    engine = create_engine(
        "sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False}
    )
    Base.metadata.create_all(engine, tables=[TermsDocument.__table__])
    with engine.connect() as connection:
        yield connection
    engine.dispose()


def _doc(**overrides) -> TermsSeed:
    values = dict(
        doc_key="terms_of_service",
        version=1,
        consent_version=1,
        title="서비스 이용약관",
        body="제1조 (목적)\n이 약관은 …\n---\n부칙\n이 약관은 2026년 9월 1일부터 시행합니다.",
        is_required=True,
        effective_at=date(2026, 9, 1),
        retired_at=None,
    )
    values.update(overrides)
    return TermsSeed(**values)


def _rows(conn) -> list[tuple]:
    table = TermsDocument.__table__
    return [
        tuple(r)
        for r in conn.execute(
            select(
                table.c.id,
                table.c.doc_key,
                table.c.version,
                table.c.body,
                table.c.retired_at,
            ).order_by(table.c.id)
        )
    ]


# --- 레포에 실린 파일 ---


def test_repo_terms_files_cover_history_and_three_locales() -> None:
    docs = {doc.key: doc for doc in read_terms_dir(DEFAULT_TERMS_DIR)}

    assert {
        ("terms_of_service", 1, "ko-KR", "KR"),
        ("privacy", 1, "ko-KR", "KR"),
        ("marketing", 1, "ko-KR", "KR"),
    } <= set(docs)
    for key, required in (
        (("terms_of_service", 1, "ko-KR", "KR"), True),
        (("privacy", 1, "ko-KR", "KR"), True),
        (("marketing", 1, "ko-KR", "KR"), False),
    ):
        doc = docs[key]
        assert doc.consent_version == 1
        assert doc.effective_at == date(2026, 9, 1)
        assert doc.is_required is required
        assert doc.title
        assert len(doc.body) > 100

    for locale, jurisdiction in (
        ("ko-KR", "KR"),
        ("en-US", "GLOBAL"),
        ("ja-JP", "GLOBAL"),
    ):
        localized = {
            key[0]: doc
            for key, doc in docs.items()
            if key[2:] == (locale, jurisdiction) and doc.consent_version == 2
        }
        assert {
            "terms_of_service",
            "privacy_policy",
            "privacy_consent",
            "marketing",
            "payment_terms",
            "payment_privacy_consent",
            "payment_third_party",
            "identity_privacy_consent",
        } <= set(localized)
        assert localized["terms_of_service"].is_required is True
        assert localized["privacy_consent"].is_required is True

    assert docs[("privacy", 1, "ko-KR", "KR")].retired_at == date(2026, 9, 25)
    assert TERMS_TABLE not in SEED_TABLES


# --- 파일 형식 ---


def test_render_and_parse_are_inverse_including_dashes_and_crlf(tmp_path: Path) -> None:
    doc = _doc()
    text = render_terms_file(doc)

    assert text.endswith("\n") and not text.endswith("\n\n")
    assert parse_terms_text(text, name=doc.filename) == doc
    assert parse_terms_text(text.replace("\n", "\r\n"), name=doc.filename) == doc

    path = tmp_path / doc.filename
    path.write_bytes(text.encode("utf-8"))
    assert parse_terms_file(path) == doc

    retired = _doc(doc_key="privacy", retired_at=date(2026, 9, 15))
    assert parse_terms_text(render_terms_file(retired), name=retired.filename) == retired


@pytest.mark.parametrize(
    ("mutate", "message"),
    [
        (lambda t: t.replace("\n---\n", "\n===\n"), "---"),
        (lambda t: t.replace('"format": "dokilabs-terms/1"', '"format": "x/9"'), "형식"),
        (lambda t: t.replace('"version": 1', '"version": 0'), "version"),
        (lambda t: t.replace('"doc_key": "terms_of_service"', '"doc_key": "eula"'), "doc_key"),
        (lambda t: t[:-1], "개행"),
    ],
)
def test_parse_rejects_malformed_files(mutate, message: str) -> None:
    doc = _doc()
    with pytest.raises(TermsSeedError, match=message):
        parse_terms_text(mutate(render_terms_file(doc)), name=doc.filename)


def test_parse_rejects_filename_that_disagrees_with_header() -> None:
    doc = _doc()
    with pytest.raises(TermsSeedError, match="파일명"):
        parse_terms_text(render_terms_file(doc), name="terms_of_service.v2.md")


def test_read_terms_dir_rejects_missing_dir_and_duplicates(tmp_path: Path) -> None:
    with pytest.raises(TermsSeedError, match="디렉터리"):
        read_terms_dir(tmp_path / "nope")

    doc = _doc()
    (tmp_path / doc.filename).write_bytes(render_terms_file(doc).encode("utf-8"))
    (tmp_path / "zz.md").write_bytes(render_terms_file(doc).encode("utf-8"))
    with pytest.raises(TermsSeedError, match="파일명"):
        read_terms_dir(tmp_path)


# --- 로더 ---


def test_load_terms_is_additive_and_idempotent(conn) -> None:
    docs = [_doc(), _doc(doc_key="marketing", is_required=False)]

    assert load_terms(conn, docs, dry_run=False) == (2, 0, 0)
    first = _rows(conn)
    assert [(r[1], r[2]) for r in first] == [("terms_of_service", 1), ("marketing", 1)]

    assert load_terms(conn, docs, dry_run=False) == (0, 2, 0)
    assert _rows(conn) == first


def test_load_terms_dry_run_writes_nothing(conn) -> None:
    assert load_terms(conn, [_doc()], dry_run=True) == (1, 0, 0)
    assert _rows(conn) == []


def test_load_terms_refuses_a_changed_published_body(conn) -> None:
    load_terms(conn, [_doc()], dry_run=False)
    before = _rows(conn)

    with pytest.raises(TermsSeedError, match="terms_of_service v1") as excinfo:
        load_terms(conn, [_doc(body=_doc().body + " 수정")], dry_run=False)
    assert "body" in str(excinfo.value)
    assert _rows(conn) == before


def test_load_terms_retirement_rules(conn) -> None:
    load_terms(conn, [_doc(doc_key="privacy")], dry_run=False)

    # NULL → 날짜: 노출 종료를 기록한다.
    assert load_terms(conn, [_doc(doc_key="privacy", retired_at=date(2026, 9, 15))], dry_run=False) == (0, 0, 1)
    assert _rows(conn)[0][4] == date(2026, 9, 15)
    # 같은 날짜: 아무것도 하지 않는다.
    assert load_terms(conn, [_doc(doc_key="privacy", retired_at=date(2026, 9, 15))], dry_run=False) == (0, 1, 0)
    # 다른 날짜, 또는 파일이 다시 NULL: 사람이 봐야 한다.
    with pytest.raises(TermsSeedError, match="retired_at"):
        load_terms(conn, [_doc(doc_key="privacy", retired_at=date(2026, 10, 1))], dry_run=False)
    with pytest.raises(TermsSeedError, match="retired_at"):
        load_terms(conn, [_doc(doc_key="privacy")], dry_run=False)


def test_load_terms_requires_the_table(tmp_path: Path) -> None:
    engine = create_engine("sqlite://", poolclass=StaticPool)
    with engine.connect() as bare:
        with pytest.raises(TermsSeedError, match="alembic upgrade head"):
            load_terms(bare, [_doc()], dry_run=False)


def test_subscription_terms_do_not_raise_required_signup_consent():
    docs = read_terms_dir(DEFAULT_TERMS_DIR)
    existing = [d for d in docs if d.doc_key != "subscription_terms"]
    subscriptions = [d for d in docs if d.doc_key == "subscription_terms"]
    assert {d.locale for d in subscriptions} == {"ko-KR", "en-US", "ja-JP", "hi-IN", "es-ES"}
    assert all(not d.is_required for d in subscriptions)
    assert all("owner@example.com" in d.body for d in subscriptions)
    from app.services.terms import consent_version
    assert consent_version(docs) == consent_version(existing)
