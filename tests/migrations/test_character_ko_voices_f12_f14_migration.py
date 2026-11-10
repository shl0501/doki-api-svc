"""194 — 정다온·윤서린·남규리의 한국어 목소리를 ko-F-12·13·14 로 바꾼다.

실 PostgreSQL 에서 193 → 194 를 돌려 ko 행만 바뀌고 다른 언어 행·목록 밖 캐릭터는 그대로임,
같이 쓰던 묶음은 갈라짐, 묶음이 없던 캐릭터는 새 묶음을 받음을 고정한다.
"""

from __future__ import annotations

import psycopg

from tests.migrations.conftest import _rows, _upgrade

BEFORE = "193_content_segments"
AFTER = "194_character_ko_voices_f12_f14"
ONE_AI = "61a12029-bc92-4753-97b5-1eb3c71b962c"
ENGLISH = "2543a035-0d46-4643-ade5-630f83f0950f"
F3 = "8270c0b3-c1d9-4e09-9558-25761a2d68c8"
F9 = "9e0e0540-5619-46a9-b24f-10b3d4a682c9"
F12 = "105badef-01c2-43d8-a840-65682b91c911"  # ko-F-12 → 정다온
F13 = "8f30205f-b813-4031-9008-cdbb82cf5daf"  # ko-F-13 → 윤서린
F14 = "0fb5100a-8ad6-43a8-81c5-236e5e750846"  # ko-F-14 → 남규리


def _bundle(connection: psycopg.Connection, name: str, rows: list[tuple[str, str]]) -> int:
    bundle = connection.execute(
        "INSERT INTO character_voice (name) VALUES (%s) RETURNING id", (name,)
    ).fetchone()[0]
    for language, voice in rows:
        connection.execute(
            "INSERT INTO character_voice_language (character_voice_id, language, voice_id) "
            "VALUES (%s, %s, %s)",
            (bundle, language, voice),
        )
    return bundle


def _character(connection: psycopg.Connection, name: str, handle: str, bundle: int | None) -> None:
    connection.execute(
        "INSERT INTO character (voice_id, name, handle, character_uid) "
        "VALUES (%s, %s, %s, gen_random_uuid())",
        (bundle, name, handle),
    )


def _voices(database_url: str) -> dict[str, dict[str, str]]:
    rows = _rows(
        database_url,
        "SELECT c.name, l.language, l.voice_id, c.voice_id AS bundle FROM character c "
        "LEFT JOIN character_voice_language l ON l.character_voice_id = c.voice_id",
    )
    out: dict[str, dict[str, str]] = {}
    for row in rows:
        entry = out.setdefault(row["name"], {"bundle": row["bundle"]})
        if row["language"]:
            entry[row["language"]] = str(row["voice_id"])
    return out


def test_three_characters_get_new_ko_voice_and_others_stay(migration_db):
    _upgrade(BEFORE)
    with psycopg.connect(migration_db, autocommit=True) as connection:
        # 정다온: 자기 묶음(ko F-3 + en). 윤서린·유이: 한 묶음을 같이 쓴다. 남규리: 묶음 없음.
        _character(connection, "정다온", "jung-daon",
                   _bundle(connection, "jung-daon", [("ko", F3), ("en", ENGLISH)]))
        shared = _bundle(connection, "shared", [("ko", F9), ("en", ENGLISH)])
        _character(connection, "윤서린", "yoon-seorin", shared)
        _character(connection, "유이", "yui", shared)
        _character(connection, "남규리", "yoon-chaerin", None)
        _character(connection, "이하은", "lee-haeun",
                   _bundle(connection, "lee-haeun", [("ko", ONE_AI)]))

    _upgrade(AFTER)

    voices = _voices(migration_db)
    # 자기 묶음: ko 만 바뀌고 en 은 그대로.
    assert voices["정다온"]["ko"] == F12 and voices["정다온"]["en"] == ENGLISH
    # 같이 쓰던 묶음: 윤서린만 새 묶음으로 떨어져 나가고 en 을 가져간다. 유이는 F-9 그대로.
    assert voices["윤서린"]["ko"] == F13 and voices["윤서린"]["en"] == ENGLISH
    assert voices["윤서린"]["bundle"] != shared
    assert voices["유이"]["bundle"] == shared and voices["유이"]["ko"] == F9
    # 묶음이 없던 캐릭터: handle 이름의 새 묶음과 ko 행.
    assert voices["남규리"]["ko"] == F14
    assert _rows(
        migration_db,
        f"SELECT name FROM character_voice WHERE id = {voices['남규리']['bundle']}",
    ) == [{"name": "yoon-chaerin"}]
    # 목록 밖 캐릭터는 그대로.
    assert voices["이하은"]["ko"] == ONE_AI
