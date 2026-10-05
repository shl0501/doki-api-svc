import psycopg
import pytest

from tests.migrations.conftest import _downgrade, _rows, _upgrade

BASE = "113_hide_yui_and_daeun"
HINDI = "114_member_preferred_locale_hi"


def test_hindi_upgrade_preserves_preferences_and_downgrade_refuses_data_loss(migration_db):
    _upgrade(BASE)
    with psycopg.connect(migration_db, autocommit=True) as connection:
        for locale in (None, "ko-KR", "en-US", "ja-JP"):
            connection.execute("INSERT INTO member (nickname, preferred_locale) VALUES (%s, %s)", (str(locale), locale))
        with pytest.raises(psycopg.errors.CheckViolation):
            connection.execute("INSERT INTO member (preferred_locale) VALUES ('hi-IN')")
    before = _rows(migration_db, "SELECT id, preferred_locale FROM member ORDER BY id")
    _upgrade(HINDI)
    assert _rows(migration_db, "SELECT id, preferred_locale FROM member ORDER BY id") == before
    with psycopg.connect(migration_db, autocommit=True) as connection:
        connection.execute("INSERT INTO member (preferred_locale) VALUES ('hi-IN')")
        with pytest.raises(psycopg.errors.CheckViolation):
            connection.execute("INSERT INTO member (preferred_locale) VALUES ('fr-FR')")
    with pytest.raises(RuntimeError, match="hi-IN preferences must be migrated"):
        _downgrade(BASE)
    assert _rows(migration_db, "SELECT preferred_locale FROM member WHERE preferred_locale = 'hi-IN'") == [{"preferred_locale": "hi-IN"}]
    with psycopg.connect(migration_db, autocommit=True) as connection:
        connection.execute("UPDATE member SET preferred_locale = 'en-US' WHERE preferred_locale = 'hi-IN'")
    _downgrade(BASE)
    with psycopg.connect(migration_db, autocommit=True) as connection:
        with pytest.raises(psycopg.errors.CheckViolation):
            connection.execute("INSERT INTO member (preferred_locale) VALUES ('hi-IN')")
    _upgrade(HINDI)
