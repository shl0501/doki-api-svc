"""150 — 캐릭터 7명의 한국어 목소리를 ko base Voice 로 바꾼다.

실 PostgreSQL 에서 149 → 150 을 돌려 이름으로 찾기, 같이 쓰던 묶음 분리(다른 언어 행은 따라감),
묶음이 없던 캐릭터의 새 묶음, ko 행 갱신, 목록 밖 캐릭터는 그대로임을 고정한다.
"""

from __future__ import annotations

import psycopg

from tests.migrations.conftest import _rows, _upgrade

BEFORE = "149_android_content_switches"
AFTER = "150_character_ko_base_voices"
ONE_AI = "61a12029-bc92-4753-97b5-1eb3c71b962c"
ENGLISH = "2543a035-0d46-4643-ade5-630f83f0950f"
F2 = "fe81ff18-34a4-4628-8c41-f5bbd8650c94"  # ko-F-2 → 이서연
F5 = "f313d247-851d-4ad0-b474-55096cd58f34"  # ko-F-5 → 박세라
F10 = "3c084d4f-d510-4694-8a42-6fd356a8eb23"  # ko-F-10 → 남규리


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


def test_listed_characters_get_their_ko_base_voice_and_others_stay(migration_db):
    _upgrade(BEFORE)
    with psycopg.connect(migration_db, autocommit=True) as connection:
        # 이서연: 자기 묶음(ko 1-ai + en). 박세라·유이: 한 묶음을 같이 쓴다. 남규리: 묶음 없음.
        _character(connection, "이서연", "lee-seoyeon",
                   _bundle(connection, "lee-seoyeon", [("ko", ONE_AI), ("en", ENGLISH)]))
        shared = _bundle(connection, "shared", [("ko", ONE_AI), ("en", ENGLISH)])
        _character(connection, "박세라", "park-sera", shared)
        _character(connection, "유이", "yui", shared)
        _character(connection, "남규리", "nam-gyuri", None)

    _upgrade(AFTER)

    voices = _voices(migration_db)
    # 자기 묶음: ko 만 바뀌고 en 은 그대로.
    assert voices["이서연"]["ko"] == F2 and voices["이서연"]["en"] == ENGLISH
    # 같이 쓰던 묶음: 박세라만 새 묶음으로 떨어져 나가고 en 을 가져간다. 유이는 1-ai 그대로.
    assert voices["박세라"]["ko"] == F5 and voices["박세라"]["en"] == ENGLISH
    assert voices["박세라"]["bundle"] != shared
    assert voices["유이"]["bundle"] == shared and voices["유이"]["ko"] == ONE_AI
    # 묶음이 없던 캐릭터: handle 이름의 새 묶음과 ko 행.
    assert voices["남규리"]["ko"] == F10
    assert _rows(
        migration_db,
        f"SELECT name FROM character_voice WHERE id = {voices['남규리']['bundle']}",
    ) == [{"name": "nam-gyuri"}]
