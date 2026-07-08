---
name: "llmwiki-context"
description: "Read repository LLMWiki context before planning, changing, or reviewing code."
---
# llmwiki-context

Use this skill before planning, implementing, or reviewing repository changes.

## Steps

1. Read `llmwiki/index.md` and follow its Task Routing table to the documents that match the task. Do not read the whole wiki.
2. Read `llmwiki/policy.md` only when the task creates or updates LLMWiki documents.
3. Identify likely changed files, modules, flows, and decisions.
4. Search `llmwiki/` for related decision, contract, architecture, domain, module, symbol, flow, and runbook documents.
5. For API route, schema, frontend-facing behavior, or test safety changes, read the relevant documents under `llmwiki/contracts/`.
6. For package boundary or runtime composition changes, read the relevant documents under `llmwiki/architecture/`.
7. For domain rule changes (auth, post, character), read the relevant documents under `llmwiki/domains/`.
8. If a wiki document depends on source context, inspect relevant entries under `llmwiki/raw/`.
9. Prefer `current` knowledge, but treat `raw/` documents as evidence rather than current contracts.
10. If a document is `superseded`, follow `superseded_by`.
11. Read the referenced code and tests before relying on the document.
12. If durable intent, decision, evidence, conflict, root cause, or review constraint appears, use `llmwiki-ingest`.
13. Report conflicts between code, tests, and LLMWiki instead of resolving them silently.

## Language Policy

- Preserve titles, headings, frontmatter `description`, filenames, endpoints, commands, code paths, and enum values in English or their original identifier form.
- Write user-facing LLMWiki body prose, bullet explanations, and table description cells in Korean.
- Do not translate code blocks, JSON examples, URLs, Markdown link targets, or source paths.
- Treat English-only user-facing body prose as a validation failure.

## Output

Return:

- Relevant decisions and constraints.
- Stable API, frontend, or test contracts.
- Business or technical invariants.
- Module responsibilities.
- Known side effects and failure modes.
- Related tests.
- Stale, conflicting, or missing knowledge.
- Human-context questions.
- Repository-relative paths used as evidence.

Do not modify files.
