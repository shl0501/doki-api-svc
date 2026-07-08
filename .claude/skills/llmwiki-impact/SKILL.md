---
name: "llmwiki-impact"
description: "Assess whether code changes require LLMWiki updates before a pull request."
---
# llmwiki-impact

Use this skill after code, test, CI, script, or documentation changes.

## Steps

1. Inspect the Git diff between the base branch and current work.
2. Identify changed behavior, API contracts, frontend-visible behavior, test safety coverage, invariants, side effects, module boundaries, and operational risks.
3. Find related LLMWiki documents.
4. Compare the diff with existing LLMWiki guidance.
5. Check whether the change requires a raw source entry or a `llmwiki/log.md` maintenance entry.
6. Choose one primary classification:
   - `no_knowledge_change`
   - `update_existing_document`
   - `new_decision_required`
   - `new_contract_document_required`
   - `new_code_document_required`
   - `supersede_existing_decision`
   - `human_context_required`
7. List required knowledge tasks separately from the classification.
8. Run `python scripts/llmwiki validate`.
9. Prepare the pull request Knowledge impact summary.

## Rules

- Do not update rationale without evidence.
- API route, schema, frontend-facing behavior, or cross-layer test safety changes require checking `llmwiki/contracts/`.
- If code and LLMWiki conflict, classify as `human_context_required` unless the fix is explicitly requested.
- If "No knowledge change" is selected, provide a concrete reason.
- If LLMWiki documents were updated, add a `llmwiki/log.md` entry.
- If the update depends on original human context, external research, prior plans, root cause analysis, review constraint, or a conflict, use `llmwiki-ingest`.
- If raw evidence should change current wiki knowledge, use `llmwiki-synthesize`.
- CI checks format; reviewers check truth.
- Preserve titles, headings, frontmatter `description`, filenames, endpoints, commands, code paths, and enum values in English or their original identifier form.
- Write user-facing LLMWiki body prose, bullet explanations, and table description cells in Korean.
- Do not translate code blocks, JSON examples, URLs, Markdown link targets, or source paths.
