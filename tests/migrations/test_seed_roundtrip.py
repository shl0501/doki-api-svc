from __future__ import annotations

from dataclasses import dataclass
from uuid import UUID

import psycopg

from scripts.seed import DEFAULT_PATH, cmd_load

from .conftest import _upgrade


@dataclass(frozen=True)
class SeedIdentities:
    characters: frozenset[tuple[int, str, UUID, bool]]
    chapters: frozenset[
        tuple[int, int, int, UUID, str | None, str | None, str | None, int | None, str | None]
    ]


def _read_identities(database_url: str) -> SeedIdentities:
    with psycopg.connect(database_url) as connection:
        characters = connection.execute(
            "SELECT id, handle, character_uid, is_active FROM character"
        ).fetchall()
        chapters = connection.execute(
            "SELECT id, character_id, number, chapter_uid, chapter_slug, title, goal, "
            "turn_limit, chat_chapter_revision "
            "FROM character_chapter"
        ).fetchall()
    return SeedIdentities(frozenset(characters), frozenset(chapters))


def test_seed_bundle_loads_twice_without_changing_catalog_identities(migration_db) -> None:
    _upgrade("head")

    assert cmd_load(DEFAULT_PATH, replace=False, dry_run=False) == 0
    first = _read_identities(migration_db)
    assert len(first.characters) == 7
    assert len(first.chapters) == 21
    assert sum(chapter[4] is not None for chapter in first.chapters) == 15

    assert cmd_load(DEFAULT_PATH, replace=False, dry_run=False) == 0
    assert _read_identities(migration_db) == first
