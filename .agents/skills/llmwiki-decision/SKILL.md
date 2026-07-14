---
name: "llmwiki-decision"
description: "Capture durable technical decisions for the Git-based LLMWiki."
---
# llmwiki-decision

Use this skill when a durable technical or product-engineering choice is made.

## Use When

- Selecting or deferring a framework, model, API, or infrastructure path.
- Defining data ownership, API contracts, event contracts, or storage boundaries.
- Choosing a staged rollout strategy.
- Accepting technical debt.
- Replacing or changing an existing decision.

## Steps

1. State the problem.
2. Record current constraints.
3. List the selected option.
4. Record why it was selected.
5. List alternatives considered.
6. Explain why alternatives are not selected under current conditions.
7. Attach evidence such as PRs, issues, experiments, costs, or human explanation.
8. Record downsides and technical debt.
9. Define measurable reconsideration conditions.
10. Mark missing evidence as open questions.
11. If the decision uses human-provided context, external research, prior plans, root cause analysis, review constraint, or a conflict, use `llmwiki-ingest` and list the raw document in `source_refs` or `related_docs`.
12. Add a short entry to `llmwiki/log.md` when the decision document is created, superseded, or promoted.
13. **Selective backlink**: For each document listed in `related_docs`, ask: "Would a reader of that document need to know this decision to correctly understand it?" If yes, open the document and add this decision to its `related_docs`. If the link is just for completeness or cross-reference without changing the reader's understanding, skip it.

## Rules

- New decision documents start as `status: draft`.
- Confirm the next free ADR number against the remote base branch (`git ls-tree origin/main --name-only llmwiki/decisions/`) immediately before opening the PR — parallel branches can claim the same number, and the later-merging branch renumbers (observed: two ADR-0007s on 2026-07-15).
- A decision reaches `status: current` when the author is confident and the PR reviewer has confirmed it.
- Use `verification: corroborated` only when evidence beyond inference exists.
- Do not invent past rationale from code alone.
- Treat `llmwiki/raw/` as evidence, not as current contract.
- Preserve titles, headings, frontmatter `description`, filenames, endpoints, commands, code paths, and enum values in English or their original identifier form.
- Write user-facing LLMWiki body prose, bullet explanations, and table description cells in Korean.
- Do not translate code blocks, JSON examples, URLs, Markdown link targets, or source paths.
