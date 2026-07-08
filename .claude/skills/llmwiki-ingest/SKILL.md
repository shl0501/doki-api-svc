---
name: "llmwiki-ingest"
description: "Use when a durable development event should be captured as LLMWiki raw evidence: user intent, design decision, external evidence, code/wiki conflict, root cause, review constraint, or maintenance context."
---
# llmwiki-ingest

Use this skill to capture raw evidence during AI-assisted development. Raw documents are evidence, not current contracts.

Primary workflow: create the raw markdown directly from `llmwiki/templates/raw.md`. A CLI ingest helper may be used if available, but it is optional and does not replace validation.

## Capture Policy

Capture automatically when an event is durable:

- `intent`: user requests product/API/security/domain behavior that may outlive the turn.
- `decision`: a design or implementation choice with tradeoffs is selected or deferred.
- `evidence`: external docs, official specs, PR review, or operational evidence informs the work.
- `conflict`: user request, code, tests, or wiki disagree.
- `root_cause`: debugging reveals reusable failure knowledge.
- `review_constraint`: review feedback creates a lasting compatibility or safety constraint.
- `maintenance`: LLMWiki maintenance context should be preserved.

Do not capture transient test output, syntax errors, full shell logs, code diffs, formatting nits, secrets, credentials, tokens, or long chain-of-thought.

## Steps

1. Classify `event_type`.
2. Check for secrets or credentials. If present, do not save; ask for redacted input.
3. Create a `llmwiki/raw/YYYY-MM-DD-short-topic.md` document from `llmwiki/templates/raw.md`.
4. Set `status: archived`, `source_layer: raw`, `synthesis_status: pending`, and `ingested_into: []`.
5. Add the document to `llmwiki/raw/index.md`.
6. Add a short capture entry to `llmwiki/log.md`.
7. Run `python scripts/llmwiki validate`.

## Rules

- Notify the user that raw was captured; do not ask first unless sensitive data is suspected.
- Do not require a CLI command before creating raw. Prefer direct markdown creation and validator feedback.
- Keep raw concise: preserve the original intent/evidence and a short agent note, not a transcript dump.
- If the raw event conflicts with current wiki, report the conflict and leave resolution to `llmwiki-synthesize` or a human decision.
- Do not promote raw to current wiki knowledge just because it was captured.
- Preserve identifiers, paths, endpoints, commands, enum values, JSON, and URLs in their original form.
