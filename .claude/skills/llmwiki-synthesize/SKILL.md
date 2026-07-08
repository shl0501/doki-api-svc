---
name: "llmwiki-synthesize"
description: "Use when LLMWiki raw evidence should be incorporated into current wiki knowledge, contracts, ADRs, domains, flows, architecture docs, or maintenance logs."
---
# llmwiki-synthesize

Use this skill to turn `llmwiki/raw/` evidence into current wiki knowledge. Synthesis updates wiki documents; it does not treat raw as current truth by itself.

## Steps

1. Read `llmwiki/index.md` and `llmwiki/policy.md`.
2. Read the raw document and its `related_docs`.
3. Read referenced code and tests before trusting or rewriting current behavior.
4. Decide the target:
   - contract update
   - domain/flow/architecture update
   - new or superseded ADR
   - runbook/glossary update
   - blocked synthesis requiring human context
5. Update or create wiki documents with Korean body prose.
6. Update the raw document:
   - `synthesis_status: ingested` and non-empty `ingested_into`, or
   - `synthesis_status: blocked` with an explanation in the body.
7. Add a maintenance entry to `llmwiki/log.md`.
8. Run `python scripts/llmwiki validate` and `python scripts/sync-agent-skills --check` if skills changed.

## Rules

- If raw conflicts with code/test, report the conflict instead of silently changing wiki.
- If raw conflicts with a current ADR, create or update a decision document; do not bury the decision in a contract.
- New AI-created durable knowledge starts as `draft` unless a human explicitly confirms it should be `current`.
- Raw capture can be automatic, but current wiki promotion must be justified by code/test evidence, human decision context, or explicit review.
- Do not invent rationale. Mark missing rationale as an open question or blocked synthesis.
- Preserve titles, headings, frontmatter `description`, filenames, endpoints, commands, code paths, enum values, JSON, URLs, and Markdown link targets in their original form.
