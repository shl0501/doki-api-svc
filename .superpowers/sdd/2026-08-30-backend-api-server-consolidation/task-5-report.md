# Task 5 Report — Final Character and Chapter Catalog

## Status

Implemented and committed in `bc9e20e` (`feat: add character and chapter identity catalog`).

## Implementation

- Added the cold-rebuild-only `038_character_catalog` revision directly after `037_chat_stream_operation`.
- Added non-null unique UUID identity for `character.character_uid` and `character_chapter.chapter_uid`.
- Added the final nullable-content `character_chapter` schema with the required cascade, uniqueness, number, and turn-limit constraints. No historical backfill or seed identity machinery was added.
- Registered `CharacterChapter` in both model export graphs and added the `Character.chapters` relationship without changing survivor call, stage, media, action, clip, or stream relationships.
- Extended ledger character creation to issue one character UUID and exactly three independently generated chapter slot UUIDs in the same transaction.
- Added `parse_chapters`, `apply_chapters`, and `list_chapters`. Parsing enforces exactly three numbered stages (`STRANGER`, `ACQUAINTANCE`, `FLIRTING`), and apply validates character and all chapter UIDs before mutating any content column. The service never commits.
- Added one-fetch catalog loading so activation and explicit sync use the same catalog body and validation service.
- Composed catalog behavior into the survivor admin route: admin responses expose `characterUid` and `chapterSlots`, activation commits the flag and synchronized chapter content atomically, and explicit sync preserves slot PK/UID identity.
- Added `GET /api/v1/characters/{id}/chapters`, returning `chapterUid` only for active characters with synchronized content. Existing public character response schemas remain unchanged and do not expose `characterUid`.
- Preserved all existing route methods and survivor-only `call_enabled`, `is_active`, `chat_character_id`, stage/call, admin/media/action/clip behavior.

## TDD RED Evidence

Command:

```bash
MIGRATION_TEST_DATABASE_URL=postgresql://postgres:postgres@127.0.0.1:55439/postgres \
uv run pytest -q tests/migrations/test_character_catalog_migration.py \
  tests/test_character_chapter_model.py tests/test_character_chapter_sync.py \
  tests/test_character_chapter_api.py tests/test_character_ledger.py
```

Result before production changes: exit 2 during collection with four expected errors. Python could not import `app.models.character.character_chapter` or `app.services.character.chapter_sync`, confirming the tests were RED because Task 5 behavior was absent.

## GREEN Evidence

Focused catalog command from the brief:

```text
24 passed, 9 warnings in 2.05s
```

The first GREEN attempt was `23 passed, 1 failed`; the old 200-response fixture supplied no JSON body. It was corrected to represent a readable catalog object, after which all 24 focused tests passed.

Broader preservation command from the brief:

```text
84 passed, 69 warnings in 5.26s
```

Full suite, once in default order with the migration database:

```bash
MIGRATION_TEST_DATABASE_URL=postgresql://postgres:postgres@127.0.0.1:55439/postgres \
uv run pytest -q
```

```text
439 passed, 176 warnings in 20.00s
```

Additional checks:

- `uv run python -m compileall -q ...`: passed.
- `python scripts/sync-agent-skills --check`: passed (`Skill copies are synchronized`).
- `git diff --check`: passed.

## Files Changed

Created:

- `alembic/versions/038_character_catalog.py`
- `app/models/character/character_chapter.py`
- `app/services/character/chapter_sync.py`
- `app/api/schemas/chapter.py`
- `tests/migrations/test_character_catalog_migration.py`
- `tests/test_character_chapter_model.py`
- `tests/test_character_chapter_sync.py`
- `tests/test_character_chapter_api.py`

Modified:

- `app/models/character/character.py`
- `app/models/character/__init__.py`
- `app/models/__init__.py`
- `app/services/character/ledger.py`
- `app/api/schemas/admin.py`
- `app/api/routes/admin.py`
- `app/api/routes/characters.py`
- `tests/test_character_ledger.py`
- `tests/test_api_surface_contract.py`

## Self-Review

- Donor completeness: final UID fields, three slots, nullable catalog content, parsing, UID/stage validation, explicit sync, activation sync, admin identity fields, and public chapter identity are present.
- Survivor preservation: the commit changes no stream files, seed bundles, call/stage models, or survivor media/action/clip route bodies. The API surface regression test confirms every prior route/method remains and the two new routes are added to the union.
- Atomicity: `apply_chapters` performs all character/slot identity checks before assigning content, contains no commit, and route-level activation/sync owns the single commit. Failure tests confirm no content or activation flag survives a mismatch.
- API shape: admin-only `characterUid`/`chapterSlots` and public chapter-only `chapterUid` are pinned. Existing public profile output is explicitly checked not to contain `characterUid`.
- Migration scope: revision chain is exactly `037_chat_stream_operation -> 038_character_catalog`; downgrade removes only the chapter table and character UID constraint/column; no backfill or fixed seed identities exist.
- Open Task 5 findings: none.

## Concerns

- `python scripts/llmwiki validate` is not green because of pre-existing repository documentation state: one missing `related_docs` target in `llmwiki/raw/2026-07-15-chat-v1-1-bubble-split-task-1.md` and three stale-source warnings. Task 5 did not modify those files.
- The passing test suite reports existing Starlette/Alembic deprecations and the documented SQLite teardown foreign-key-cycle warning; no new test failure is associated with them.
