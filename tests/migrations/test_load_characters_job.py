"""캐릭터 등록 잡 — 시드 묶음 뒤에 추가한 캐릭터가 새 환경에도 생기는지.

prod 는 빈 DB 에 migrate → seed 순서로 시작했다. 정다온(139)은 빈 DB 에서 건너뛰었고 10-12 묶음에는
없어서 prod 에 영영 생기지 않았다. 같은 순서로 재현하고, 잡이 그 뒤를 메우는지 본다.
"""

from __future__ import annotations

import psycopg

from scripts import load_characters, seed
from tests.migrations.conftest import _rows, _upgrade

HANDLE = "jung-daon"


def test_fresh_environment_gets_characters_added_after_the_bundle(migration_db, capsys) -> None:
    _upgrade("head")
    assert seed.cmd_load(seed.DEFAULT_PATH, replace=False, dry_run=False) == 0
    assert _rows(migration_db, f"SELECT id FROM character WHERE handle = '{HANDLE}'") == []
    bundle_max = _rows(migration_db, "SELECT max(id) AS n FROM character")[0]["n"]

    assert load_characters.main([]) == 0

    character = _rows(
        migration_db,
        "SELECT id, character_uid, name, voice_id, is_active, call_enabled, chat_enabled "
        f"FROM character WHERE handle = '{HANDLE}'",
    )[0]
    # 시드가 id 를 직접 넣은 뒤라도 번호가 겹치지 않는다.
    assert character["id"] > bundle_max
    assert str(character["character_uid"]) == load_characters.character_uid(HANDLE)
    assert character["name"] == "정다온"
    assert all(character[k] is False for k in ("is_active", "call_enabled", "chat_enabled"))
    stages = _rows(
        migration_db,
        f"SELECT stage_no, stage_uid, mode, turn_limit FROM character_stage WHERE character_id = {character['id']} ORDER BY stage_no",
    )
    assert [(s["stage_no"], s["mode"], s["turn_limit"]) for s in stages] == [
        (1, "MISSION", 10), (2, "MISSION", 10), (3, "MISSION", 10), (4, "FREE_CHAT", None),
    ]
    assert [str(s["stage_uid"]) for s in stages] == [load_characters.stage_uid(HANDLE, n) for n in (1, 2, 3, 4)]
    voices = _rows(
        migration_db,
        f"SELECT language, voice_id FROM character_voice_language WHERE character_voice_id = {character['voice_id']}",
    )
    assert [(v["language"], str(v["voice_id"])) for v in voices] == [("ko", "105badef-01c2-43d8-a840-65682b91c911")]  # ko-F-12

    # 다음 배포: 아무것도 하지 않고, 운영자가 바꾼 값을 되돌리지 않는다.
    with psycopg.connect(migration_db) as conn:
        conn.execute(f"UPDATE character SET tagline = '편집한 소개', is_active = true WHERE handle = '{HANDLE}'")
    capsys.readouterr()
    assert load_characters.main([]) == 0
    assert "0 created" in capsys.readouterr().out
    assert _rows(migration_db, f"SELECT tagline, is_active FROM character WHERE handle = '{HANDLE}'") == [
        {"tagline": "편집한 소개", "is_active": True}
    ]
    assert _rows(migration_db, f"SELECT count(*) AS n FROM character_stage WHERE character_id = {character['id']}")[0]["n"] == 4


def test_environment_registered_by_migration_is_left_alone(migration_db, capsys) -> None:
    """dev 처럼 139 가 이미 등록한 환경 — 같은 uid 로 찾아 건너뛴다."""
    _upgrade("138_drop_member_content_locale")
    with psycopg.connect(migration_db) as conn:
        conn.execute("INSERT INTO character(id,name,handle,character_uid) VALUES (990,'기존 캐릭터','existing-character',gen_random_uuid())")
    _upgrade("head")
    before = _rows(migration_db, "SELECT count(*) AS n FROM character")[0]["n"]
    assert _rows(migration_db, f"SELECT count(*) AS n FROM character WHERE handle = '{HANDLE}'")[0]["n"] == 1

    capsys.readouterr()
    assert load_characters.main([]) == 0
    out = capsys.readouterr().out
    assert f"skip: 이미 있음 — {HANDLE}" in out
    # 정다온은 그대로이고, 뒤에 정의한 캐릭터만 새로 생긴다.
    added = len(load_characters.load_definitions()) - 1
    assert f"{added} created" in out
    assert _rows(migration_db, "SELECT count(*) AS n FROM character")[0]["n"] == before + added
    assert _rows(migration_db, f"SELECT count(*) AS n FROM character WHERE handle = '{HANDLE}'")[0]["n"] == 1


def test_new_characters_join_their_home_chips(migration_db) -> None:
    _upgrade("head")
    assert seed.cmd_load(seed.DEFAULT_PATH, replace=False, dry_run=False) == 0
    assert load_characters.main([]) == 0
    rows = _rows(
        migration_db,
        "SELECT c.handle, cc.key FROM character_category_member m "
        "JOIN character c ON c.id = m.character_id JOIN character_category cc ON cc.id = m.category_id "
        "WHERE c.handle IN ('seo-doha', 'cha-yugeon', 'yoon-chaei') ORDER BY c.handle, cc.key",
    )
    assert [(r["handle"], r["key"]) for r in rows] == [
        ("cha-yugeon", "anime"), ("cha-yugeon", "male"),
        ("seo-doha", "male"),
        ("yoon-chaei", "anime"), ("yoon-chaei", "female"),
    ]


def test_dry_run_writes_nothing(migration_db) -> None:
    _upgrade("head")
    assert seed.cmd_load(seed.DEFAULT_PATH, replace=False, dry_run=False) == 0
    assert load_characters.main(["--dry-run"]) == 0
    assert _rows(migration_db, f"SELECT id FROM character WHERE handle = '{HANDLE}'") == []
