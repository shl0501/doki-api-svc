---
schema_version: "llmwiki-1.0"
id: "ADR-0004"
type: "decision"
title: "Denormalized Counter Strategy — Atomic Delta vs Live COUNT"
description: "shorts.like_count and character.total_follower use atomic delta UPDATE with coalesce; gallery uses live COUNT with no cache column"
status: "current"
owners:
  - "TBD"
tags:
  - "counters"
  - "concurrency"
  - "like"
applies_to:
  - "app/services/shorts/service.py"
  - "app/services/character/follow.py"
  - "app/services/gallery/service.py"
source_refs:
  - kind: "raw"
    path: "llmwiki/raw/2026-07-09-backend2-reconstruction-and-phase-a.md"
related_docs:
  - "ADR-0003-erd-v2-restructure.md"
  - "ADR-0011-character-profile-fields.md"
verification: "corroborated"
created_at: "2026-07-09"
updated_at: "2026-07-09"
review_after: "2027-01-09"
---
# Context

쇼츠·팔로우·갤러리에 좋아요/팔로워 수가 노출된다. 일부 테이블은 캐시 카운터 컬럼(`shorts.like_count`, `character.total_follower`)을 갖고, 갤러리는 카운터 컬럼이 없다.

# Problem

캐시 카운터를 어떻게 갱신할지 통일해야 한다. 순진한 read-modify-write(파이썬에서 `+1`)는 동시 요청에서 드리프트한다. 또 시드/수입 데이터로 카운터가 실제 행 수와 다를 수 있다.

# Decision Constraints

- 카운터가 `NULL`일 수 있는 컬럼에서 응답 필드는 `int`(비-nullable)여야 한다.
- 동시 좋아요/팔로우에서 카운터가 유실되면 안 된다.
- 시드값(수입된 팔로워 수 등)을 재계산으로 덮어쓰면 안 된다.

# Decision

- **캐시 컬럼이 있는 경우**(shorts.like_count, character.total_follower): 행이 실제로 삽입/삭제될 때만 **원자적 SQL UPDATE**로 델타를 적용한다 — `UPDATE ... SET x = coalesce(x, 0) ± 1`. 갱신 후 ORM 객체는 stale이므로 값을 재조회하고 `int(v or 0)`로 coalesce한다.
- **캐시 컬럼이 없는 경우**(gallery): 매 조회 시 `gallery_like`를 `COUNT` 집계한다(목록은 `GROUP BY` 배치 1쿼리).
- 멱등성: 좋아요/팔로우는 존재 여부를 먼저 확인해 실제 행 변화가 있을 때만 카운터를 건드린다.

# Decision Rationale

- 원자적 UPDATE는 read-modify-write 드리프트를 제거하고, coalesce는 `NULL` 카운터를 안전하게 처리하며, 델타는 시드값을 보존한다.
- 갤러리는 카운터 컬럼이 없어 `COUNT`와 목록 집계가 **동일 원천(gallery_like)**에서 파생되므로 두 경로 간 드리프트가 원천적으로 불가능하다. 프로필 하단 페이지네이션은 부하가 낮아 캐시가 불필요하다.

# Alternatives Considered

- 모든 카운터를 매 조회 재계산(recount).
- 파이썬 측 read-modify-write 델타.

# Why Alternatives Are Not Selected Now

recount는 시드/수입 카운터를 실제 행 수로 덮어써 데이터를 잃는다. 파이썬 측 델타는 동시 요청에서 lost update로 드리프트한다.

# Evidence

- `app/services/shorts/service.py`·`app/services/character/follow.py`가 원자적 델타 + 재조회를 구현한다.
- `app/services/gallery/service.py`가 `COUNT` 집계를 사용한다.
- 회귀 테스트: `total_follower` NULL→0, like_count 델타, 갤러리 좋아요 멱등.

# Accepted Downsides And Technical Debt

- 좋아요/팔로우가 check-then-insert라, 동시 중복 요청은 UNIQUE 제약에 걸려 `IntegrityError`→500이 될 수 있다(pre-check가 대부분 처리, 극단 경합은 Phase B 백로그).
- 회원/캐릭터 삭제 기능 도입 시 CASCADE가 캐시 카운터를 드리프트시킨다 → 재보정 스크립트 필요(Phase B).

# Must Preserve

- 캐시 카운터 갱신은 원자적 UPDATE + coalesce를 유지한다(파이썬 측 read-modify-write 금지).
- 좋아요/팔로우의 멱등성(행 변화가 있을 때만 카운터 변경)을 유지한다.

# Reconsider When

- 특정 갤러리 게시글이 매우 높은 좋아요를 축적해 `COUNT`가 부담이 될 때(캐시 컬럼 도입 검토).
- 동시 중복 좋아요의 500이 실제 문제가 될 때(`INSERT ... ON CONFLICT DO NOTHING` 검토).

# Related Code And Documents

- `app/services/shorts/service.py`, `app/services/character/follow.py`, `app/services/gallery/service.py`
- [ADR-0003 ERD v2 Restructure](ADR-0003-erd-v2-restructure.md)

# Open Questions

없음.
