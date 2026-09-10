---
name: "llmwiki-maintain"
description: "Run periodic LLMWiki maintenance: raw backlog, catalog drift, provenance coverage, stale wiki health, archive candidates, and safe catalog fixes."
---
# llmwiki-maintain

Use this skill before a PR, during weekly maintenance, or when raw/wiki drift is suspected.

## Steps

1. Read `llmwiki/index.md` and `llmwiki/policy.md`.
2. Run `python scripts/llmwiki maintain`.
3. For `raw_pending`, decide whether each raw needs synthesis. If yes, use `llmwiki-synthesize`.
4. For `raw_blocked`, check whether the blocker still needs human context.
5. For `raw_orphaned_ingestion`, update target wiki `source_refs` or correct the raw `ingested_into` entry.
6. For `wiki_review_due`, read referenced code and decide whether the document remains current, should be updated, or should be downgraded to `draft`.
7. For `wiki_contradiction`, check whether the conflict is resolved. If resolved, remove the marker and record the resolution evidence in raw or an ADR. If unresolved, request human context.
8. For `catalog_drift`, run `python scripts/llmwiki maintain --fix-catalog` or edit `llmwiki/raw/index.md` directly.
9. For `archive_candidates`, do not move files without explicit user approval.
10. Add an entry to `llmwiki/log.md` for any maintenance change.
11. Run `python scripts/llmwiki validate` and `python scripts/sync-agent-skills --check`.

## Rules

- Do not delete raw documents automatically.
- Do not rewrite raw body text during maintenance.
- Treat `raw/` as evidence, not current contract.
- Current wiki promotion requires code/test evidence, human decision context, or explicit review.
- Preserve identifiers, paths, endpoints, commands, enum values, JSON, URLs, and Markdown link targets.
- Keep catalog table descriptions as faithful Korean localizations of the English frontmatter `description`; when its meaning changes, update the localized row in the same change.
