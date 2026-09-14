"""079 마이그레이션이 기존 통화 행을 정확히 백필하고 제약을 세우는지 확인한다.

PostgreSQL 이 필요하다(`MIGRATION_TEST_DATABASE_URL`). 통합 환경에서 돈다.
"""

import psycopg
import pytest

from tests.migrations.conftest import _downgrade, _rows, _upgrade
from tests.migrations.test_stage_consolidation_migration import seed_old


def _seed_statuses(db) -> None:
    # seed_old 의 video_chatting 두 행은 started_at·ended_at 이 모두 NULL 이다.
    #   id 1: 시작만 있다 → active
    #   id 2: 시작과 종료가 있다 → ended
    # 그리고 둘 다 없는 행과, 타임스탬프로 복원할 수 없는 declined 행을 더 만든다.
    db.execute("UPDATE video_chatting SET started_at = now() WHERE id = 1")
    db.execute(
        "UPDATE video_chatting SET started_at = now() - interval '1 hour',"
        " ended_at = now() WHERE id = 2"
    )
    db.execute(
        "INSERT INTO video_chatting(id, member_character_id, character_id, member_id)"
        " VALUES (3, 1, 1, 1)"
    )
    db.execute(
        "INSERT INTO video_chatting(id, member_character_id, character_id, member_id, status)"
        " VALUES (4, 1, 1, 1, 'declined')"
    )


def test_status_is_backfilled_from_timestamps_then_constrained(migration_db):
    _upgrade("061_chat_history_refs")
    seed_old(migration_db)
    with psycopg.connect(migration_db) as db:
        _seed_statuses(db)

    _upgrade("079_video_chatting_status_check")

    assert _rows(migration_db, "SELECT id, status FROM video_chatting ORDER BY id") == [
        {"id": 1, "status": "active"},
        {"id": 2, "status": "ended"},
        {"id": 3, "status": "requested"},
        {"id": 4, "status": "declined"},
    ]
    with psycopg.connect(migration_db) as db:
        with pytest.raises(psycopg.errors.NotNullViolation):
            db.execute(
                "INSERT INTO video_chatting(id, member_character_id, character_id, member_id)"
                " VALUES (5, 1, 1, 1)"
            )
    with psycopg.connect(migration_db) as db:
        with pytest.raises(psycopg.errors.CheckViolation):
            db.execute("UPDATE video_chatting SET status = 'bogus' WHERE id = 1")


def test_downgrade_returns_the_column_to_free_string(migration_db):
    _upgrade("061_chat_history_refs")
    seed_old(migration_db)
    _upgrade("079_video_chatting_status_check")

    _downgrade("078_drop_member_affinity_base")

    with psycopg.connect(migration_db) as db:
        db.execute(
            "INSERT INTO video_chatting(id, member_character_id, character_id, member_id)"
            " VALUES (6, 1, 1, 1)"
        )
        db.execute("UPDATE video_chatting SET status = 'anything' WHERE id = 1")
    assert _rows(migration_db, "SELECT status FROM video_chatting WHERE id = 1") == [
        {"status": "anything"}
    ]
