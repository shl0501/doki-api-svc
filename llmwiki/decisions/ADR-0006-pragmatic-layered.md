---
schema_version: "llmwiki-1.0"
id: "ADR-0006"
type: "decision"
title: "Pragmatic Layered Architecture — Route / Service / Model, No Repository"
description: "Thin routes, domain logic in app/services, SQLAlchemy models accessed directly without a repository abstraction"
status: "current"
owners:
  - "TBD"
tags:
  - "architecture"
  - "layering"
applies_to:
  - "app/api"
  - "app/services"
  - "app/models"
source_refs:
  - kind: "human"
    ref: "구 백엔드 레이어링 원칙을 backend2로 이관 확인"
related_docs:
  - "ADR-0005-opaque-cursor.md"
verification: "corroborated"
created_at: "2026-07-09"
updated_at: "2026-07-09"
review_after: "2027-01-09"
---
# Context

backend2는 FastAPI + SQLAlchemy 2.x async 스택이다. 계층 구조와 데이터 접근 추상화 수준을 정해야 한다.

# Problem

라우트·비즈니스 로직·데이터 접근을 어떻게 나눌지, repository 패턴 같은 추상화를 둘지 정한다.

# Decision Constraints

- 서브에이전트가 태스크 단위로 파일을 이해·수정하므로 파일 책임이 좁아야 한다.
- 테스트는 aiosqlite 인메모리로 DB 없이 돌아야 한다.

# Decision

3계층을 얇게 유지하고 repository 추상화는 두지 않는다.

- `app/api/routes` — 얇은 라우트(요청 파싱·의존성·응답 스키마 변환·`db.commit`).
- `app/services/<domain>` — 도메인 로직(쿼리·업서트·카운터). 재사용 유틸은 `app/services/common`.
- `app/models` — SQLAlchemy 모델. 서비스가 `AsyncSession`으로 직접 접근한다.
- 응답 스키마는 `app/api/schemas`.

# Decision Rationale

- repository를 두지 않으면 SQLAlchemy의 표현력을 그대로 쓰고 보일러플레이트가 줄어든다.
- 얇은 라우트 + 도메인 서비스 분리로 파일 책임이 좁아 서브에이전트가 컨텍스트에 담기 쉽다.

# Alternatives Considered

- Repository 패턴(도메인과 ORM 사이 추상화 계층).
- 라우트에 로직을 직접 두는 단층 구조.

# Why Alternatives Are Not Selected Now

repository는 이 규모에서 추상화 비용이 이득을 넘는다. 단층은 라우트가 비대해져 테스트·재사용이 어렵다.

# Evidence

- `app/api/routes`·`app/services`·`app/models`·`app/api/schemas` 디렉토리 구조.
- Phase A의 모든 도메인(auth·character·shorts·gallery·conversation·credit)이 이 패턴을 따른다.

# Accepted Downsides And Technical Debt

- ORM 결합이 서비스에 직접 노출되므로, DB 엔진 교체 시 서비스 수정 범위가 넓다(현재 요구 아님).

# Must Preserve

- 라우트는 얇게, 도메인 로직은 서비스에, 재사용 유틸은 `common`에 둔다.
- 커밋은 라우트(요청 경계)에서 수행한다.

# Reconsider When

- 여러 데이터 소스나 저장소 교체가 요구되어 추상화가 실이익이 될 때.

# Related Code And Documents

- `app/api`, `app/services`, `app/models`
- [ADR-0005 Opaque Cursor](ADR-0005-opaque-cursor.md)

# Open Questions

없음.
