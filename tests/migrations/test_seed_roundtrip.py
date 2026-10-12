from __future__ import annotations

from dataclasses import dataclass
from uuid import UUID

import psycopg

from scripts.seed import DEFAULT_PATH, DEFAULT_TERMS_DIR, cmd_load, read_terms_dir

from .conftest import _upgrade


@dataclass(frozen=True)
class SeedIdentities:
    characters: frozenset[tuple[int, str, UUID, bool]]
    chapters: frozenset[
        tuple[
            int,
            int,
            int,
            UUID,
            str | None,
            str | None,
            str | None,
            int | None,
            str | None,
            str,
            str,
        ]
    ]


def _read_terms(database_url: str) -> frozenset[tuple]:
    with psycopg.connect(database_url) as connection:
        rows = connection.execute(
            "SELECT id, doc_key, version, consent_version, body, retired_at FROM terms_document"
        ).fetchall()
    return frozenset(rows)


def _read_identities(database_url: str) -> SeedIdentities:
    with psycopg.connect(database_url) as connection:
        characters = connection.execute(
            "SELECT id, handle, character_uid, is_active FROM character"
        ).fetchall()
        chapters = connection.execute(
            "SELECT id, character_id, stage_no, stage_uid, stage_slug, title, goal, "
            "turn_limit, chat_content_revision, mode, entry_relationship_stage "
            "FROM character_stage"
        ).fetchall()
    return SeedIdentities(frozenset(characters), frozenset(chapters))


def test_seed_bundle_loads_twice_without_changing_catalog_identities(migration_db) -> None:
    _upgrade("head")

    assert cmd_load(DEFAULT_PATH, replace=False, dry_run=False) == 0
    first = _read_identities(migration_db)
    first_terms = _read_terms(migration_db)
    assert len(first_terms) == len(read_terms_dir(DEFAULT_TERMS_DIR))
    assert len(first.characters) == 11
    assert len(first.chapters) == 38
    assert sum(chapter[9] == "MISSION" for chapter in first.chapters) == 33
    assert sum(chapter[9] == "FREE_CHAT" for chapter in first.chapters) == 5
    assert sum(chapter[4] is not None for chapter in first.chapters) == 20

    assert cmd_load(DEFAULT_PATH, replace=False, dry_run=False) == 0
    assert _read_identities(migration_db) == first
    assert _read_terms(migration_db) == first_terms

    # --replace 는 번들 테이블만 비운다. 게시된 약관은 id 까지 그대로 남는다.
    assert cmd_load(DEFAULT_PATH, replace=True, dry_run=False) == 0
    assert _read_identities(migration_db) == first
    assert _read_terms(migration_db) == first_terms
