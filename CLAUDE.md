# Repository Agent Instructions

Before planning, changing, or reviewing this repository:

1. Read `llmwiki/index.md` and follow its Task Routing table to the documents that match your task. Do not read the whole wiki.
2. If code and LLMWiki conflict, report the conflict instead of silently resolving it.

When creating or updating LLMWiki documents:

- Read `llmwiki/policy.md` first. It applies only when you write wiki documents, not when you only change code.
- Keep titles, headings, frontmatter `description`, filenames, endpoints, commands, code paths, and enum values in English or their original identifier form.
- Write user-facing body prose, bullet explanations, and table description cells in Korean.
- Do not translate code blocks, JSON examples, URLs, Markdown link targets, or source paths.
- Mark unresolved conflicts inside documents with a `> ⚠️ Contradiction:` blockquote.
- `python scripts/llmwiki validate` fails when user-facing body prose is left as English-only prose.

Project basics:

- FastAPI + SQLAlchemy 2.x async, managed with uv. Tests: `uv run pytest` (aiosqlite in-memory, no DB needed).
- Migrations: `uv run alembic upgrade head`. Visual reference docs live in `docs/`.

After code or documentation changes, run:

```bash
python scripts/llmwiki validate
python scripts/sync-agent-skills --check
```
