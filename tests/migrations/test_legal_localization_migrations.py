import psycopg
import pytest

from tests.migrations.conftest import _downgrade, _upgrade


def test_terms_localization_downgrade_refuses_published_translation(migration_db):
    _upgrade("091_terms_localization")
    with psycopg.connect(migration_db) as db:
        db.execute(
            """
            INSERT INTO terms_document (
                doc_key, version, locale, jurisdiction, consent_version,
                title, body, is_required, effective_at
            ) VALUES ('terms_of_service', 1, 'en-US', 'US', 1,
                      'Terms', 'Published text', true, CURRENT_DATE)
            """
        )

    with pytest.raises(RuntimeError, match="cannot be collapsed without data loss"):
        _downgrade("090_action_consent")


def test_consent_region_downgrade_refuses_recorded_document_region(migration_db):
    _upgrade("092_consent_document_region")
    with psycopg.connect(migration_db) as db:
        db.execute("INSERT INTO member (id, status) VALUES (1, 'active')")
        db.execute(
            """
            INSERT INTO member_consent (
                member_id, terms_locale, terms_jurisdiction, last_source
            ) VALUES (1, 'ko-KR', 'KR', 'web')
            """
        )

    with pytest.raises(RuntimeError, match="cannot be removed without data loss"):
        _downgrade("091_terms_localization")
