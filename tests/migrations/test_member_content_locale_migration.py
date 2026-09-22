from uuid import uuid4

import psycopg
import pytest

from tests.migrations.conftest import _downgrade, _rows, _upgrade

BASE_REVISION = "088_stage_intro_panels"
LOCALE_REVISION = "089_member_content_locale"


def _insert_member(url: str, *, locale: str | None = None) -> int:
    with psycopg.connect(url, autocommit=True) as connection:
        if locale is None:
            return connection.execute(
                "INSERT INTO member (nickname) VALUES (%s) RETURNING id",
                (f"content-locale-{uuid4().hex}",),
            ).fetchone()[0]
        return connection.execute(
            "INSERT INTO member (nickname, content_locale) VALUES (%s, %s) RETURNING id",
            (f"content-locale-{uuid4().hex}", locale),
        ).fetchone()[0]


def test_upgrade_backfills_existing_members_and_enforces_default_and_check(migration_db):
    _upgrade(BASE_REVISION)
    legacy_member_id = _insert_member(migration_db)

    _upgrade(LOCALE_REVISION)

    assert _rows(
        migration_db,
        "SELECT id, content_locale FROM member WHERE id = %s" % legacy_member_id,
    ) == [{"id": legacy_member_id, "content_locale": "ko"}]

    default_member_id = _insert_member(migration_db)
    assert _rows(
        migration_db,
        "SELECT content_locale FROM member WHERE id = %s" % default_member_id,
    ) == [{"content_locale": "ko"}]

    for locale in ("ko", "en", "ja"):
        assert _insert_member(migration_db, locale=locale)

    with psycopg.connect(migration_db, autocommit=True) as connection:
        with pytest.raises(psycopg.errors.CheckViolation):
            connection.execute(
                "INSERT INTO member (nickname, content_locale) VALUES (%s, 'fr')",
                (f"content-locale-{uuid4().hex}",),
            )
        with pytest.raises(psycopg.errors.NotNullViolation):
            connection.execute(
                "INSERT INTO member (nickname, content_locale) VALUES (%s, NULL)",
                (f"content-locale-{uuid4().hex}",),
            )


def test_downgrade_removes_column_and_upgrade_restores_it(migration_db):
    _upgrade(LOCALE_REVISION)
    member_id = _insert_member(migration_db, locale="en")

    _downgrade(BASE_REVISION)
    with psycopg.connect(migration_db, autocommit=True) as connection:
        assert (
            connection.execute(
                "SELECT 1 FROM information_schema.columns "
                "WHERE table_name = 'member' AND column_name = 'content_locale'"
            ).fetchone()
            is None
        )

    _upgrade(LOCALE_REVISION)
    assert _rows(
        migration_db,
        "SELECT id, content_locale FROM member WHERE id = %s" % member_id,
    ) == [{"id": member_id, "content_locale": "ko"}]
