---
schema_version: "llmwiki-1.0"
id: "FLOW-XXXX"
type: "flow"
title: "Flow title"
description: "한 문장 요약 — 무엇이 시작점이고 무엇이 끝인가"
status: "draft"
owners:
  - "TBD"
tags:
  - "flow"
applies_to:
  - "app/path/to/entrypoint.py"
source_refs:
  - kind: "code"
    path: "app/path/to/file.py"
related_docs:
  - "../decisions/ADR-XXXX.md"
  - "../domains/relevant-domain.md"
verification: "inferred"
created_at: "YYYY-MM-DD"
updated_at: "YYYY-MM-DD"
review_after: "YYYY-MM-DD"
---
# Flow title

이 문서는 [시작점]부터 [끝]까지의 실행 경로를 추적한다.

## 전체 흐름 요약

```
[진입점]
  → [1] 단계 설명
  → [2] 단계 설명
  → ...
  → [N] 최종 결과
```

특이사항이 있다면 여기에 적는다 (예: DB 호출 없음, 외부 네트워크 요청 있음 등).

---

## [1] 단계 이름

`app/path/to/file.py`

단계 설명. 비직관적인 동작이나 제약만 적는다. 코드가 그대로 설명하는 내용은 생략.

---

## [2] 단계 이름

...

---

## 오류 경로

| 원인 | HTTP 상태 또는 예외 |
|---|---|
| 원인 설명 | 결과 |

## Change Guidelines

- 이 흐름에 DB 조회를 추가하거나 외부 의존성이 생기면 관련 ADR과 domain 문서를 함께 갱신한다.
- 단계 순서나 module 경계가 바뀌면 이 문서를 갱신한다.
