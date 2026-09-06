---
schema_version: "llmwiki-1.0"
id: "ARCH-POLICY-001"
type: "architecture"
title: "LLMWiki Policy"
description: "Rules for recording long-lived backend engineering context for AI and humans"
status: "current"
owners:
  - "johnhuh619"
tags:
  - "llmwiki"
  - "policy"
applies_to:
  - "llmwiki"
  - "agent-skills"
source_refs:
  - kind: "human"
    ref: "Backend LLMWiki injection plan, 2026-06-23"
  - kind: "raw"
    path: "llmwiki/raw/2026-07-09-backend2-reconstruction-and-phase-a.md"
related_docs:
  - "index.md"
verification: "corroborated"
created_at: "2026-06-23"
updated_at: "2026-09-07"
review_after: "2026-10-09"
---
# LLMWiki Policy

LLMWiki는 사람과 LLM이 함께 읽는 backend knowledge portal이다. code와 test만으로 안정적으로 보존하기 어려운 장기 맥락을 기록한다. 결정 이유, 제약, 받아들인 tradeoff, invariant, side effect, 변경 지침을 남긴다.

## Authority

- 현재 동작의 기준은 code와 test다.
- 원문 근거와 과거 입력의 기준은 `raw/`다.
- 검토된 의도, 제약, contract, 변경 risk의 기준은 wiki 문서다.
- LLM maintenance session의 연속성 기준은 [LLMWiki Maintenance Log](log.md)다.
- 작성자, 시점, 승인 이력은 Git과 pull request가 가진다.
- code와 LLMWiki가 충돌하면 어느 한쪽을 조용히 고치지 말고, 충돌 사실을 기록한 뒤 사람의 맥락을 요청한다.

## Layer Model

| Layer | 책임 |
|---|---|
| `code/test` | 현재 실제 동작과 회귀 안전성의 기준이다. |
| `raw/` | 사람이 준 요청, 조사 결과, 과거 계획, review 맥락 같은 원문 근거를 보관한다. |
| wiki documents | `raw`, code, test를 합성한 현재 실행용 지식을 제공한다. |
| `log.md` | LLM이 언제 무엇을 읽고 갱신했는지 maintenance 이력을 남긴다. |

## Recording Scope

기록한다:

- 오래 유지될 architecture와 product 결정
- API, auth, security, integration contract 관련 맥락
- service boundary, invariant, side effect, operational risk 관련 맥락
- code만으로 명확하지 않은 domain rule
- 위험한 수정을 피하는 데 필요한 변경 지침
- AI-assisted 개발 중 발생한 durable intent, decision, evidence, conflict, root cause, review constraint

기록하지 않는다:

- secret, credential, local environment 값, 개인 log
- pull request에 남겨야 할 임시 review comment
- 줄 단위 구현 설명
- 검증되지 않은 business rationale
- transient test output, syntax error, full shell log, code diff 자체

## Raw Capture

- agent는 durable knowledge event를 감지하면 사용자 승인 없이 `raw/`에 직접 자동 캡처하고 사용자에게 알린다.
- raw 생성의 primary workflow는 agent가 `llmwiki/templates/raw.md`를 따라 markdown을 작성하는 것이다. CLI ingest는 형식 오류를 줄이기 위한 optional helper이지 신뢰 경계가 아니다.
- raw 문서는 전체 transcript, full shell log, code diff가 아니라 durable signal과 agent note를 압축한 event packet이어야 한다.
- secret, credential, token이 의심되면 저장하지 않고 redaction을 요청한다.
- raw 문서의 frontmatter와 body 전체는 secret pattern 검사를 통과해야 한다.
- raw 문서의 `related_docs`와 `ingested_into`는 존재하는 repo 내부 문서를 가리켜야 한다.
- 모든 raw 문서는 [Raw Sources](raw/index.md)에 catalog되어야 한다.
- `synthesis_status: blocked` raw는 `## Blocked Reason`에 합성이 막힌 이유를 기록해야 한다.
- raw capture는 현재 지식 확정이 아니다. wiki synthesis 또는 decision review를 거쳐야 한다.
- `synthesis_status: pending` raw는 아직 반영되지 않은 근거이고, `ingested` raw는 `ingested_into`에 기록된 문서에 반영된 근거다.

## Maintenance

- `python scripts/llmwiki maintain`은 raw backlog, provenance coverage, wiki health, catalog drift를 report한다.
- 기본 maintenance command는 read-only다. 자동으로 raw 본문, wiki 문서, 상태값을 바꾸지 않는다.
- `python scripts/llmwiki maintain --json`은 agent가 안정적으로 읽을 수 있는 `items`와 `counts` 구조를 출력한다.
- `python scripts/llmwiki maintain --fix-catalog`만 안전한 자동수정으로 허용한다. 이 option은 `llmwiki/raw/index.md`의 `Sources` table을 갱신하지만 raw 본문은 수정하지 않는다.
- `archive_candidates`는 파일 이동 제안일 뿐이다. raw 파일 이동이나 삭제는 사용자 승인 없이는 수행하지 않는다.
- `log.md`에는 최근 entry만 유지한다. 오래된 entry는 반기 단위로 `log-archive/YYYY-h1.md` 또는 `YYYY-h2.md`로 회전한다. entry 본문은 수정하지 않고 위치만 옮기며, 회전 시 상대 링크만 새 위치 기준으로 조정한다.

## Lifecycle

- 모든 새 문서는 `draft`에서 시작한다.
- 작성자가 내용이 현재 기준으로 정확하다고 판단하면 `current`로 올린다.
- `current` 문서는 관련 코드나 동작이 바뀌면 즉시 `draft`로 내린다.
- `raw` 문서는 `archived` 상태로 보관하고 현재 contract처럼 직접 인용하지 않는다.
- 문서가 다른 문서로 대체되면 `superseded`로 표시하고 `superseded_by`를 기재한다.
- PR reviewer는 `draft` → `current` 전환이 적절한지 확인한다.
- `verification`은 근거 수준을 나타낸다: `inferred`는 코드를 읽어 추론한 내용이고, `corroborated`는 사람이 직접 확인했거나 다른 문서/테스트가 뒷받침하는 내용이다.

## Ownership

- `owners`는 이 문서를 마지막으로 의미있게 수정한 사람의 GitHub username이다.
- AI가 문서를 생성하면 `owners`를 임시값으로 남기고, PR 작성자가 실제 GitHub username으로 채운다.
- 문서를 실질적으로 수정한 사람은 `owners`를 자신의 username으로 갱신한다.

## Index Lines

- `type: index` 문서는 카탈로그가 아니라 라우터다. 항목을 나열할 때는 링크만 두지 말고, 그 문서를 펼칠지 판단할 수 있는 한 줄 설명을 함께 둔다.
- 인덱스 줄 설명은 대상 문서의 영어 frontmatter `description` 의미를 충실하게 재사용한 한글 현지화 문장으로 작성한다. frontmatter `description`의 의미가 바뀌면 이를 재사용하는 한글 인덱스 줄도 같은 변경에서 함께 갱신한다.
- 루트 라우터([Index](index.md))의 Task Routing 표는 "작업 의도 → 먼저 읽을 문서" 매핑을 유지한다. 새 knowledge area나 도메인 문서를 추가하면 라우팅 행도 추가한다.

## Contradictions

- code, test, wiki, raw 사이의 충돌을 발견하면 어느 한쪽을 조용히 고치지 않는다. 사실이 확정될 때까지 관련 wiki 문서 본문에 `> ⚠️ Contradiction:` blockquote로 양쪽 주장과 출처를 남긴다.
- `python scripts/llmwiki maintain`은 wiki 문서에 남아 있는 contradiction marker를 report한다. 해소된 contradiction은 marker를 제거하고 해소 근거를 raw 또는 ADR로 남긴다.

## Document Language

- title, heading, frontmatter `description`, filename, endpoint, command, code path, enum 값은 영어 또는 원래 식별자를 유지한다.
- 사용자가 읽는 body prose, bullet 설명, table 설명 cell은 한글로 작성한다.
- code block, JSON 예시, URL, Markdown link target은 번역하지 않는다.
- `scripts/llmwiki validate`는 user-facing body prose가 영어-only 문장으로 남아 있으면 실패해야 한다.
