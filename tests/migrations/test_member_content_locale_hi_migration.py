import psycopg
import pytest

from tests.migrations.conftest import _downgrade, _rows, _upgrade
from tests.migrations.test_profile_card_and_chaerin_migration import _stage

BASE_REVISION = "124_web_free_limits"
HINDI_REVISION = "125_content_locale_hi"


def _insert_member(connection, content_locale="ko", preferred_locale=None):
    return connection.execute(
        "INSERT INTO member (content_locale, preferred_locale) VALUES (%s, %s) RETURNING id",
        (content_locale, preferred_locale),
    ).fetchone()[0]


def _insert_card(connection, locale):
    connection.execute(
        "INSERT INTO character_profile_card (character_id, locale, name) VALUES (990, %s, %s)",
        (locale, f"name-{locale}"),
    )


def _insert_panel(connection, locale):
    connection.execute(
        "INSERT INTO character_stage_intro_panel (character_stage_id, locale, panel_no, panel_type, text) "
        "VALUES (990, %s, 1, 'MONOLOGUE', %s)",
        (locale, f"text-{locale}"),
    )


def _snapshot(url):
    return {
        "members": _rows(url, "SELECT id, content_locale, preferred_locale FROM member ORDER BY id"),
        "cards": _rows(url, "SELECT id, locale, name FROM character_profile_card ORDER BY id"),
        "panels": _rows(url, "SELECT id, locale, text FROM character_stage_intro_panel ORDER BY id"),
    }


def test_upgrade_preserves_preferences_and_content_and_accepts_hindi(migration_db):
    _upgrade(BASE_REVISION)
    with psycopg.connect(migration_db, autocommit=True) as connection:
        _stage(connection)
        for content, preferred in (("ko", None), ("en", "en-US"), ("ja", "ja-JP"), ("ko", "hi-IN")):
            _insert_member(connection, content, preferred)
        for locale in ("ko", "en", "ja"):
            _insert_card(connection, locale)
        for locale in ("en", "ja"):
            _insert_panel(connection, locale)
    before = _snapshot(migration_db)

    _upgrade(HINDI_REVISION)

    assert _snapshot(migration_db) == before
    with psycopg.connect(migration_db, autocommit=True) as connection:
        _insert_member(connection, "hi", "hi-IN")
        _insert_card(connection, "hi")
        _insert_panel(connection, "hi")
        assert connection.execute(
            "INSERT INTO member DEFAULT VALUES RETURNING content_locale, preferred_locale"
        ).fetchone() == ("ko", None)
        for content, preferred in (("fr", None), ("hi-IN", None), ("ko", "hi"), ("ko", "fr-FR")):
            with pytest.raises(psycopg.errors.CheckViolation):
                _insert_member(connection, content, preferred)
        with pytest.raises(psycopg.errors.NotNullViolation):
            _insert_member(connection, None)
        for insert in (_insert_card, _insert_panel):
            for invalid in ("fr", "hi-IN"):
                with pytest.raises(psycopg.errors.CheckViolation):
                    insert(connection, invalid)
            with pytest.raises(psycopg.errors.UniqueViolation):
                insert(connection, "hi")


@pytest.mark.parametrize("source", ["member", "member_with_hindi_ui", "card", "panel"])
def test_downgrade_refuses_hindi_without_changing_content_or_constraints(migration_db, source):
    _upgrade(HINDI_REVISION)
    with psycopg.connect(migration_db, autocommit=True) as connection:
        _stage(connection)
        if source.startswith("member"):
            _insert_member(connection, "hi", "hi-IN" if source.endswith("ui") else None)
        elif source == "card":
            _insert_card(connection, "hi")
        else:
            _insert_panel(connection, "hi")
    before = _snapshot(migration_db)

    with pytest.raises(RuntimeError, match="Hindi content must be migrated before downgrade"):
        _downgrade(BASE_REVISION)

    assert _rows(migration_db, "SELECT version_num FROM alembic_version") == [{"version_num": HINDI_REVISION}]
    assert _snapshot(migration_db) == before
    with psycopg.connect(migration_db, autocommit=True) as connection:
        _insert_member(connection, "hi", "hi-IN")


def test_downgrade_restores_checks_preserves_hindi_ui_and_can_reupgrade(migration_db):
    _upgrade(HINDI_REVISION)
    with psycopg.connect(migration_db, autocommit=True) as connection:
        _stage(connection)
        _insert_member(connection, "ja", "hi-IN")
        _insert_card(connection, "ja")
        _insert_panel(connection, "ja")
    before = _snapshot(migration_db)

    _downgrade(BASE_REVISION)

    assert _snapshot(migration_db) == before
    with psycopg.connect(migration_db, autocommit=True) as connection:
        with pytest.raises(psycopg.errors.CheckViolation):
            _insert_member(connection, "hi")
        for insert in (_insert_card, _insert_panel):
            with pytest.raises(psycopg.errors.CheckViolation):
                insert(connection, "hi")
        _insert_member(connection, "ko", "hi-IN")
    _upgrade(HINDI_REVISION)
    with psycopg.connect(migration_db, autocommit=True) as connection:
        _insert_member(connection, "hi", "hi-IN")
        _insert_card(connection, "hi")
        _insert_panel(connection, "hi")
