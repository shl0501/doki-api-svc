"""마이그레이션이 언어별 문구를 넣고 뺄 때의 규칙(app/db/migration_copy.py). DB 없이 돈다."""

import pytest
import sqlalchemy as sa

from app.db.migration_copy import add_copy, fill, load_config, remove_copy, save_config, unfill


@pytest.mark.parametrize("current", [None, "", "   ", "\n"])
def test_fill_writes_into_a_blank_slot(current):
    entry = {"ko": "남자"} if current is None else {"ko": "남자", "yue": current}
    assert fill(entry, {"yue": "男"})
    assert entry == {"ko": "남자", "yue": "男"}


@pytest.mark.parametrize("current", ["運營", 0, ["x"]])
def test_fill_keeps_what_an_operator_wrote(current):
    entry = {"yue": current}
    assert not fill(entry, {"yue": "男"})
    assert entry == {"yue": current}


def test_unfill_removes_only_our_text():
    entry = {"ko": "남자", "yue": "男", "es": "Hombre (운영)"}
    assert unfill(entry, {"yue": "男", "es": "Hombre", "ja": "男性"})
    assert entry == {"ko": "남자", "es": "Hombre (운영)"}
    assert not unfill(entry, {"yue": "男"})


def test_add_copy_creates_missing_sources_and_fills_existing_ones():
    table = {"연인": {"ko": "연인", "yue": "運營 값"}, "모양이 다름": "글"}
    copy = {"연인": {"yue": "戀人", "en": "Lover"}, "새 원문": {"yue": "新"}, "모양이 다름": {"yue": "x"}}
    assert add_copy(table, copy)
    assert table == {
        "연인": {"ko": "연인", "yue": "運營 값", "en": "Lover"},
        "새 원문": {"yue": "新"},
        "모양이 다름": "글",
    }
    assert not add_copy(table, copy)  # 다시 돌려도 바뀌지 않는다


def test_remove_copy_undoes_add_copy_and_keeps_operator_text():
    table = {"연인": {"ko": "연인", "yue": "運營 값"}, "모양이 다름": "글"}
    copy = {"연인": {"yue": "戀人", "en": "Lover"}, "새 원문": {"yue": "新"}, "모양이 다름": {"yue": "x"}}
    add_copy(table, copy)
    assert remove_copy(table, copy)
    assert table == {"연인": {"ko": "연인", "yue": "運營 값"}, "모양이 다름": "글"}
    assert not remove_copy(table, copy)


@pytest.fixture
def conn():
    engine = sa.create_engine("sqlite://")
    with engine.begin() as connection:
        connection.execute(sa.text("CREATE TABLE app_config (key TEXT PRIMARY KEY, value TEXT)"))
        yield connection


def test_load_config_tells_a_missing_row_from_an_empty_value(conn):
    assert load_config(conn, "ui.copy") is None
    conn.execute(sa.text("INSERT INTO app_config VALUES ('ui.copy', '')"))
    assert load_config(conn, "ui.copy") == {}


def test_load_config_refuses_broken_json(conn):
    conn.execute(sa.text("INSERT INTO app_config VALUES ('ui.copy', '{broken')"))
    with pytest.raises(RuntimeError, match="not valid JSON"):
        load_config(conn, "ui.copy")


def test_save_config_round_trips_non_ascii(conn):
    conn.execute(sa.text("INSERT INTO app_config VALUES ('ui.copy', '{}')"))
    save_config(conn, "ui.copy", {"연인": {"yue": "戀人"}})
    assert load_config(conn, "ui.copy") == {"연인": {"yue": "戀人"}}
    assert "戀人" in conn.execute(sa.text("SELECT value FROM app_config")).scalar()
