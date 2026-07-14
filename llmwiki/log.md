---
schema_version: "llmwiki-1.0"
id: "LOG-LLMWIKI-MAINTENANCE"
type: "log"
title: "LLMWiki Maintenance Log"
description: "Append-only maintenance log for backend2 LLMWiki updates and agent sessions"
status: "current"
source_layer: "wiki"
owners:
  - "TBD"
tags:
  - "llmwiki"
  - "maintenance"
  - "log"
related_docs:
  - "index.md"
  - "policy.md"
  - "llm-entry.md"
source_refs:
  - kind: "raw"
    path: "llmwiki/raw/2026-07-09-backend2-reconstruction-and-phase-a.md"
verification: "corroborated"
created_at: "2026-07-09"
updated_at: "2026-07-15"
---
# LLMWiki Maintenance Log

LLM maintenance session의 연속성 기준이다. 최근 entry만 유지하고 오래된 entry는 반기 단위로 `log-archive/`로 회전한다.

## 2026-07-09 — backend2 LLMWiki 이식 및 세션 결정 기록

- 구 백엔드의 LLMWiki 시스템(정책·스키마·템플릿·CLI `scripts/llmwiki`·agent-skills·PR 템플릿)을 backend2로 이식했다. 구 백엔드의 stale 기능 콘텐츠(post/feed 도메인·구 스키마·구 API 계약·stateless-auth ADR)는 이식하지 않았다("시스템만 + 백지 기록" 방침).
- 이 세션의 durable 결정을 `raw/2026-07-09-backend2-reconstruction-and-phase-a.md`로 캡처하고 ADR-0001~0006으로 합성했다: 로그인 DB 영속화, 하이브리드 토큰, ERD v2 재설계, 카운터 전략, opaque cursor(재이관), pragmatic layered(재이관).
- 신규 도메인 문서 `domains/auth-domain.md`를 작성했다. 나머지 도메인(character·shorts·gallery·conversation·credit)은 `docs/api-spec.html`·`docs/erd.html`을 참조하며 Phase B에서 필요 시 문서화한다.
- 읽은 것: 구 백엔드 `llmwiki/policy.md`·`schema.json`·templates·ADR-0002/0007·raw/log 형식.
- 갱신한 것: policy.md의 source_refs·related_docs를 backend2 기준으로 정정. 필수 문서(index·llm-entry·raw/index·log) 신규 작성.

## 2026-07-15 — Task 7 production debug gate review constraint 캡처

- `debug=False`에서 conversation dev 폴백을 열지 않아야 한다는 리뷰 제약과, `401`·`WWW-Authenticate: Bearer`·dev 멤버 미생성을 검증하는 회귀 테스트 요구를 `raw/2026-07-15-task-7-debug-gate-review.md`에 캡처했다.

## 2026-07-15 — chat-v1 최종 리뷰: handle 계약 갭 캡처

- 안드로이드가 표시명 lowercase를 캐릭터 핸들로 쓰는 크로스레포 커플링을 `raw/2026-07-15-chat-v1-handle-contract-gap.md`에 캡처했다. 두 번째 캐릭터 전 명시적 handle 운반으로 해소 필요.

## 2026-07-15 — chat-v1.1 bubble split Task 1 intent 캡처

- LLM 응답의 paragraph segmentation, segment별 history 저장, `replies[]` API 계약 전환과 LLM 실패 시 무저장 invariant를 `raw/2026-07-15-chat-v1-1-bubble-split-task-1.md`에 캡처했다. 현재 conversation contract 문서가 없어 후속 문서화가 필요하다.

## 2026-07-15 — chat-v1/v1.1 결정·계약 합성

- ADR-0008(캐릭터 채팅 코어 이식)·ADR-0009(응답 버블 분절)을 draft로 작성하고, contracts/를 신설해 CONTRACT-0001(conversation send message API)을 등록했다.
- raw 3건(task-7 debug gate, handle contract gap, bubble split task-1)을 ingested로 전환하고 각 합성 대상에 연결했다.

