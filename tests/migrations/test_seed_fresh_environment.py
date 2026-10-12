"""빈 환경에 시드 번들이 올라가는지, 그리고 다음 배포의 적재가 잡이 다시 쓴 행과 부딪히지 않는지.

번들은 DB 에서 뽑은 스냅샷이라, "빈 DB 에 실제로 들어가는가"는 실 PostgreSQL 에 넣어 봐야 안다
(CHECK·유일 제약·FK 는 sqlite 가 대신 못 본다). 두 가지를 고정한다.

1. head 까지 올린 빈 DB 에 번들이 전부 들어간다.
2. 배포 잡이 자식 행을 새 id 로 다시 쓴 뒤에도 다음 적재가 아무것도 넣지 않는다 —
   `JOB_REWRITTEN_CHILDREN` 이 없으면 유일 제약 위반으로 배포가 seed 잡에서 멈춘다.
"""

from __future__ import annotations

import json

import psycopg

from scripts import seed
from tests.migrations.conftest import _rows, _upgrade


def _count(url: str, table: str) -> int:
    return _rows(url, f'SELECT count(*) AS n FROM "{table}"')[0]["n"]


def _rewrite_like_a_job(url: str, table: str) -> None:
    """잡이 하는 일: 같은 내용을 지우고 새 id 로 다시 넣는다."""
    with psycopg.connect(url, autocommit=True) as connection:
        columns = [
            row[0]
            for row in connection.execute(
                "SELECT column_name FROM information_schema.columns "
                "WHERE table_name = %s AND column_name <> 'id' ORDER BY ordinal_position",
                (table,),
            )
        ]
        listed = ", ".join(f'"{c}"' for c in columns)
        connection.execute(f'CREATE TEMP TABLE kept AS SELECT {listed} FROM "{table}"')
        connection.execute(f'DELETE FROM "{table}"')
        connection.execute(f'INSERT INTO "{table}" ({listed}) SELECT {listed} FROM kept')
        connection.execute("DROP TABLE kept")


def test_bundle_loads_into_a_fresh_database_and_survives_job_rewrites(migration_db, capsys) -> None:
    bundle = json.loads(seed.DEFAULT_PATH.read_text(encoding="utf-8"))
    expected = {name: len(spec["rows"]) for name, spec in bundle["tables"].items()}
    _upgrade("head")

    assert seed.cmd_load(seed.DEFAULT_PATH, replace=False, dry_run=False) == 0

    for table, rows in expected.items():
        # 마이그레이션이 먼저 넣어 둔 행이 있을 수 있어 "번들의 행이 전부 있다"로 본다.
        assert _count(migration_db, table) >= rows, table
    for table in seed.JOB_REWRITTEN_CHILDREN:
        assert _count(migration_db, table) == expected[table], table
    # JSON 컬럼의 빈 값은 SQL NULL 이다(CHOICE 가 아닌 패널은 choices 가 없어야 한다).
    assert _rows(
        migration_db,
        "SELECT count(*) AS n FROM character_stage_intro_panel "
        "WHERE panel_type <> 'CHOICE' AND choices IS NOT NULL",
    )[0]["n"] == 0

    for table in seed.JOB_REWRITTEN_CHILDREN:
        _rewrite_like_a_job(migration_db, table)
    capsys.readouterr()

    assert seed.cmd_load(seed.DEFAULT_PATH, replace=False, dry_run=False) == 0

    assert "적재 완료: 0 rows 삽입" in capsys.readouterr().out
    for table in seed.JOB_REWRITTEN_CHILDREN:
        assert _count(migration_db, table) == expected[table], table
