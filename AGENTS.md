# Repository Agent Instructions

Before planning, changing, or reviewing this repository:

1. Read `llmwiki/index.md` and follow its Task Routing table.
2. Read `llmwiki/policy.md` before writing wiki documents.
3. For login, member identity, JWT, token, or authorization changes, read `llmwiki/domains/auth-domain.md`.
4. For schema or migration changes, read `llmwiki/decisions/ADR-0003-erd-v2-restructure.md`, `docs/erd.html`, `docs/schema.sql`.
5. If code and LLMWiki conflict, report the conflict instead of silently resolving it.

When creating or updating LLMWiki documents:

- Keep titles, headings, frontmatter `description`, filenames, endpoints, commands, code paths, and enum values in English or their original identifier form.
- Write user-facing body prose, bullet explanations, and table description cells in Korean.
- Do not translate code blocks, JSON examples, URLs, Markdown link targets, or source paths.
- `python scripts/llmwiki validate` fails when user-facing body prose is left as English-only prose.

Project basics:

- FastAPI + SQLAlchemy 2.x async, managed with uv. Tests: `uv run pytest` (aiosqlite in-memory).
- Migrations: `uv run alembic upgrade head`.

After code or documentation changes, run:

```bash
python scripts/llmwiki validate
python scripts/sync-agent-skills --check
```
- Migrations that add or remove per-language copy (`{language: text}` in `ui.copy`, category labels, tab titles): use `app/db/migration_copy.py` (`fill`/`unfill`/`add_copy`/`remove_copy`, `load_config`/`save_config`). Do not re-implement the merge rule in the migration.
