import psycopg
import pytest
from sqlalchemy import create_engine, inspect

from app.config import get_settings
from app.db.base import Base
from tests.migrations.conftest import _downgrade, _rows, _upgrade

BEFORE = "106_interactive_stage_intro"
LOCALE = "107_stage_intro_panel_locale"
CARD = "108_character_profile_card"
CHAERIN = "109_register_yoon_chaerin"


def _stage(connection) -> None:
    connection.execute("INSERT INTO character(id,name,handle,character_uid) VALUES (990,'m','m-990',gen_random_uuid())")
    connection.execute(
        "INSERT INTO character_stage(id,character_id,stage_no,stage_uid,mode,entry_relationship_stage,title,goal,turn_limit) "
        "VALUES (990,990,1,gen_random_uuid(),'MISSION','STRANGER','T','G',10)"
    )
    connection.execute(
        "INSERT INTO character_stage_intro_panel(character_stage_id,panel_no,panel_type,text) VALUES (990,1,'MONOLOGUE','한국어')"
    )


def test_panel_locale_backfills_korean_and_allows_one_set_per_language(migration_db):
    _upgrade(BEFORE)
    with psycopg.connect(migration_db) as c:
        _stage(c)
    _upgrade(LOCALE)
    assert _rows(migration_db, "SELECT locale, text FROM character_stage_intro_panel WHERE character_stage_id=990") == [
        {"locale": "ko", "text": "한국어"}
    ]
    with psycopg.connect(migration_db) as c:
        c.execute(
            "INSERT INTO character_stage_intro_panel(character_stage_id,locale,panel_no,panel_type,text) "
            "VALUES (990,'ja',1,'MONOLOGUE','日本語')"
        )
    with psycopg.connect(migration_db) as c:
        with pytest.raises(psycopg.errors.UniqueViolation):
            c.execute(
                "INSERT INTO character_stage_intro_panel(character_stage_id,locale,panel_no,panel_type,text) "
                "VALUES (990,'ja',1,'MONOLOGUE','dup')"
            )
    with psycopg.connect(migration_db) as c:
        with pytest.raises(psycopg.errors.CheckViolation):
            c.execute(
                "INSERT INTO character_stage_intro_panel(character_stage_id,locale,panel_no,panel_type,text) "
                "VALUES (990,'fr',2,'MONOLOGUE','x')"
            )
    # 번역 행이 남아 있으면 되돌리지 않는다.
    with pytest.raises(RuntimeError, match="Remove translated intro panels"):
        _downgrade(BEFORE)
    with psycopg.connect(migration_db) as c:
        c.execute("DELETE FROM character_stage_intro_panel WHERE locale <> 'ko'")
    _downgrade(BEFORE)
    assert _rows(migration_db, "SELECT text FROM character_stage_intro_panel WHERE character_stage_id=990") == [
        {"text": "한국어"}
    ]


def test_profile_card_is_one_row_per_character_and_language(migration_db):
    _upgrade(CARD)
    with psycopg.connect(migration_db) as c:
        c.execute("INSERT INTO character(id,name,handle,character_uid) VALUES (990,'m','m-990',gen_random_uuid())")
        c.execute(
            "INSERT INTO character_profile_card(character_id,locale,mbti,tmi_items) "
            "VALUES (990,'ko','ISFP','[{\"text\":\"a\",\"reveal_stage\":1}]')"
        )
        c.execute("INSERT INTO character_profile_card(character_id,locale,name) VALUES (990,'en','M')")
    assert _rows(migration_db, "SELECT tmi_items FROM character_profile_card WHERE locale='ko'")[0]["tmi_items"] == [
        {"text": "a", "reveal_stage": 1}
    ]
    with psycopg.connect(migration_db) as c:
        with pytest.raises(psycopg.errors.UniqueViolation):
            c.execute("INSERT INTO character_profile_card(character_id,locale) VALUES (990,'ko')")
    with psycopg.connect(migration_db) as c:
        c.execute("DELETE FROM character WHERE id=990")
    assert _rows(migration_db, "SELECT id FROM character_profile_card") == []
    _downgrade(LOCALE)


@pytest.mark.parametrize("table", ["character_stage_intro_panel", "character_profile_card"])
def test_head_schema_matches_the_models(migration_db, table):
    _upgrade("head")
    engine = create_engine(get_settings().database_url_sync)
    try:
        columns = {c["name"]: c for c in inspect(engine).get_columns(table)}
        uniques = {u["name"]: u["column_names"] for u in inspect(engine).get_unique_constraints(table)}
        expected = Base.metadata.tables[table]
        assert set(columns) == set(expected.c.keys())
        for col in expected.c:
            assert columns[col.name]["nullable"] == col.nullable, col.name
            col_type = col.type._variant_mapping.get("postgresql", col.type)
            assert columns[col.name]["type"].compile(dialect=engine.dialect) == col_type.compile(dialect=engine.dialect), col.name
    finally:
        engine.dispose()
    if table == "character_stage_intro_panel":
        assert uniques["uq_stage_intro_panel"] == ["character_stage_id", "locale", "panel_no"]
    else:
        assert uniques["uq_character_profile_card"] == ["character_id", "locale"]


def test_chaerin_is_registered_hidden_with_three_stages_and_only_once(migration_db):
    _upgrade(CARD)
    with psycopg.connect(migration_db) as c:
        # 시드처럼 id 를 직접 넣어 시퀀스가 뒤처진 상태를 만든다.
        c.execute("INSERT INTO character(id,name,handle,character_uid) VALUES (8,'서지안','seo-jian',gen_random_uuid())")
        c.execute(
            "INSERT INTO character_stage(id,character_id,stage_no,stage_uid,mode,entry_relationship_stage,title,goal,turn_limit) "
            "VALUES (25,8,1,gen_random_uuid(),'MISSION','STRANGER','T','G',10)"
        )
    _upgrade(CHAERIN)
    character = _rows(
        migration_db,
        "SELECT id, name, job, age, is_active, call_enabled, chat_enabled, audience_rating, character_uid "
        "FROM character WHERE handle='yoon-chaerin'",
    )
    assert len(character) == 1
    row = character[0]
    assert row["id"] > 8 and row["name"] == "윤채린" and row["job"] == "아이돌"
    assert (row["is_active"], row["call_enabled"], row["chat_enabled"]) == (False, False, False)
    # 모든 환경이 같은 식별자를 받는다 — chat-svc 콘텐츠가 이 값을 받아 적는다.
    assert str(row["character_uid"]) == "6fce0054-6e09-5472-b1d5-a6e57bec43cf"
    stages = _rows(
        migration_db,
        "SELECT stage_no, mode, entry_relationship_stage, turn_limit, stage_uid FROM character_stage "
        f"WHERE character_id={row['id']} ORDER BY stage_no",
    )
    assert [(s["stage_no"], s["mode"], s["entry_relationship_stage"], s["turn_limit"]) for s in stages] == [
        (1, "MISSION", "STRANGER", 10), (2, "MISSION", "ACQUAINTANCE", 10), (3, "MISSION", "FLIRTING", 10),
    ]
    assert [str(s["stage_uid"]) for s in stages] == ['41be1bb6-ff88-5175-a4e4-d744dada628d', '68f45028-e5c7-51ce-9ecc-98b82b280844', '96998b88-d56e-5d51-8266-c640deb873c9']

    # 다시 올려도 한 명이다(이미 있으면 아무것도 하지 않는다).
    _downgrade(CARD)
    _upgrade(CHAERIN)
    assert len(_rows(migration_db, "SELECT id FROM character WHERE handle='yoon-chaerin'")) == 1
    assert len(_rows(migration_db, f"SELECT id FROM character_stage WHERE character_id={row['id']}")) == 3


def test_chaerin_is_not_registered_on_an_empty_database(migration_db):
    # 새 환경은 이 뒤에 시드가 id 를 직접 넣는다. 여기서 먼저 번호를 받으면 시드와 겹친다.
    _upgrade(CHAERIN)
    assert _rows(migration_db, "SELECT id FROM character") == []
    assert _rows(migration_db, "SELECT id FROM character_stage") == []


def test_deploy_loader_fills_story_and_card_on_postgres_and_is_repeatable(migration_db, monkeypatch):
    from scripts import load_stage_intro_panels as loader

    _upgrade(CARD)
    with psycopg.connect(migration_db) as c:
        c.execute("INSERT INTO character(id,name,handle,character_uid) VALUES (8,'m','m-8',gen_random_uuid())")
    _upgrade(CHAERIN)
    # 현행 배포 번들은 신규 locale도 포함한다. 캐릭터 등록 후 실제 배포처럼
    # 현재 head까지 migrate한 다음 최신 loader를 실행한다.
    _upgrade("head")
    monkeypatch.setattr(loader, "build_s3_client", lambda settings: object())
    monkeypatch.setattr(loader, "link_story_images", lambda conn, *, s3_client, dry_run=False: 0)
    loaded_counts = []
    for _ in range(2):
        assert loader.main([]) == 0
        loaded_counts.append((
            _rows(migration_db, "SELECT character_id,locale,count(*) AS n FROM character_profile_card GROUP BY character_id,locale ORDER BY character_id,locale"),
            _rows(migration_db, "SELECT character_stage_id,locale,count(*) AS n FROM character_stage_intro_panel GROUP BY character_stage_id,locale ORDER BY character_stage_id,locale"),
        ))
    assert loaded_counts[0] == loaded_counts[1]
    panels = _rows(
        migration_db,
        "SELECT s.stage_no, p.locale, p.panel_type, p.text, p.choices, p.presentation FROM character_stage_intro_panel p "
        "JOIN character_stage s ON s.id = p.character_stage_id JOIN character c ON c.id = s.character_id "
        "WHERE c.handle = 'yoon-chaerin' ORDER BY p.locale, s.stage_no, p.panel_no",
    )
    # 이후 migration이 추가한 캐릭터와 함께 적재해도 남규리의 언어별 내용이 온전해야 한다.
    from scripts.load_interactive_stage_stories import load_document
    sets = [s for s in load_document()["stages"] if s["character_handle"] == "yoon-chaerin"]
    expected_locales = {s.get("locale", "ko") for s in sets}
    assert {"ko", "hi"} <= expected_locales
    assert len(panels) == sum(len(s["panels"]) for s in sets)
    assert {p["locale"] for p in panels} == expected_locales
    # 사진은 사진이 들어온 언어에만 실린다(photos_pending 인 언어는 글만).
    pending_locales = {s.get("locale", "ko") for s in sets if s.get("photos_pending")}
    assert {p["locale"] for p in panels if p["panel_type"] == "PHOTO"} == expected_locales - pending_locales
    for locale in expected_locales:
        localized = [p for p in panels if p["locale"] == locale]
        assert localized[0]["presentation"]["prologue_panel_nos"] == [1, 2]
        assert [len(p["choices"]) for p in localized if p["panel_type"] == "CHOICE"] == [2, 2, 2]
    assert all(
        any("\u0900" <= character <= "\u097f" for character in p["text"])
        for p in panels if p["locale"] == "hi"
    )
    card = _rows(
        migration_db,
        "SELECT k.locale, k.mbti, k.tmi_items FROM character_profile_card k JOIN character c ON c.id = k.character_id "
        "WHERE c.handle = 'yoon-chaerin'",
    )
    assert {c["locale"] for c in card} == expected_locales
    assert all(c["mbti"] == "ENFJ" for c in card)
    assert all([i["reveal_stage"] for i in c["tmi_items"]] == [0, 1, 2, 3] for c in card)
    # 번들에 없는 원래 fixture 캐릭터는 프로필 적재 대상이 아니다.
    assert _rows(migration_db, "SELECT count(*) AS n FROM character_profile_card WHERE character_id=8")[0]["n"] == 0
