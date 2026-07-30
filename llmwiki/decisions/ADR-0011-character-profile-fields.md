---
schema_version: "llmwiki-1.0"
id: "ADR-0011"
type: "decision"
title: "Character as a Profile Entity — Drop Social Fields, Add Bio Fields"
description: "Reshape character: drop total_follower/is_online/introduce, add gender/age/description/job/height/hobby/likes/tmi, and remove the follower_count feature"
status: "draft"
owners:
  - "TBD"
tags:
  - "schema"
  - "character"
  - "migration"
applies_to:
  - "app/models/character/character.py"
  - "app/api/schemas/character.py"
  - "app/api/schemas/character_list.py"
  - "app/api/schemas/follow.py"
  - "app/services/character/follow.py"
  - "alembic/versions/017_character_profile_fields.py"
source_refs:
  - kind: "human"
    ref: "사용자 요청 — character에서 total_follower·is_online·한줄소개 제거, 신상정보(성별·나이·소개·직업·키·취미·좋아하는것·tmi) 추가"
related_docs:
  - "ADR-0003-erd-v2-restructure.md"
  - "ADR-0004-denormalized-counters.md"
verification: "corroborated"
created_at: "2026-07-18"
updated_at: "2026-07-18"
review_after: "2027-01-18"
---
# Context

character 테이블을 소셜 피드형(팔로워·온라인·한줄소개)에서 신상정보(프로필) 중심으로 재정렬한다. 제품이 캐릭터의 상세 프로필(성별·나이·직업·키·취미 등)을 노출하는 방향으로 바뀌었다.

# Problem

character가 담아야 할 필드가 팔로워 수·온라인 상태가 아니라 신상정보로 이동했다. 기존 `total_follower`는 팔로우 기능의 비정규화 캐시라 제거 시 팔로워 수 처리 방침도 함께 정해야 한다.

# Decision Constraints

- `total_follower`는 팔로우 도메인(ADR-0004)의 캐시 카운터이고, 팔로우/언팔로우·목록·프로필 응답이 이를 참조한다.
- `is_online`(ADR-0003 신설)은 목록 카드의 online 필드로만 쓰인다.
- `introduce`(한줄 소개)는 검색 필터·프로필 응답에서 쓰이며, 신규 `description`(캐릭터 소개)과 역할이 겹친다.

# Decision

- **character 컬럼 제거**: `total_follower`·`is_online`·`introduce`.
- **character 컬럼 추가**: `gender`·`age`(string)·`description`(캐릭터 소개, Text)·`job`·`height`(string)·`hobby`·`likes`·`tmi`.
- **follower_count 기능 제거**: `FollowResponse`·`CharacterCard`·프로필 응답에서 팔로워 수 필드를 없앤다. `character_follow`(팔로우 관계 기록)와 팔로우/언팔로우 동작은 유지하되, follow/unfollow는 성공 여부(bool)만 반환한다.
- **introduce→description 승계**: 검색 필터·목록 카드 설명은 `description`을 참조한다.
- **height 타입**: string(예: "170cm")으로 둔다(age와 일관, 단위·소수 표현 허용).

# Decision Rationale

- 제품이 캐릭터 상세 프로필을 노출하므로 신상 필드가 character에 직접 있는 것이 화면↔스키마 1:1로 명확하다.
- `total_follower` 캐시를 지우면 카운터 드리프트 관리(ADR-0004) 부담이 사라진다. 제품에서 팔로워 수 노출을 접기로 해 live COUNT도 불필요하다.
- age를 string으로 받는 요구에 맞춰 height도 string으로 두면 "17세"·"170cm" 같은 자유 표현을 허용한다.

# Alternatives Considered

- `total_follower` 유지(팔로워 캐시 존치).
- follower_count를 `COUNT(character_follow)` live 집계로 대체.
- height를 integer(cm)로 저장.
- 신상 필드를 별도 `character_profile` 테이블로 분리.

# Why Alternatives Are Not Selected Now

팔로워 수 노출을 접었으므로 캐시 유지·live COUNT 모두 불필요하다. height integer는 단위·소수 표현을 못 담아 age(string)와 불일치한다. 신상 필드는 character와 1:1이라 별도 테이블 분리는 조인만 늘린다.

# Evidence

- 마이그레이션 `017_character_profile`가 3개 제거·8개 추가를 반영한다(Docker DB에 적용, `alembic_version=017_character_profile` 확인).
- `GET /api/v1/characters/{id}`가 새 프로필 스키마(gender·age·description·job·height·hobby·likes·tmi)로 응답함을 확인.
- 테스트 138 passed(`test_character_profile`·`test_follow`·`test_characters_list`·`test_erd_v2_columns` 갱신).

# Accepted Downsides And Technical Debt

- 팔로우 도메인이 팔로워 수를 노출하지 않는다. 다시 필요해지면 `COUNT(character_follow)` live 집계 또는 캐시 재도입이 필요하다.
- 마이그레이션 downgrade는 스키마만 복원하고, drop된 `total_follower`·`introduce` 행 데이터는 복구하지 않는다.

# Must Preserve

- `character_follow`(팔로우 관계) 테이블과 팔로우/언팔로우 멱등 동작.
- 신규 신상 필드는 전부 nullable(선택 입력).

# Reconsider When

- 팔로워 수 UI가 다시 도입될 때.
- 온라인 상태 표시가 다시 필요할 때(구 `is_online`).
- 신상 필드가 구조화(enum·다국어·리스트)되어야 할 때.

# Related Code And Documents

- `app/models/character/character.py`, `app/api/schemas/{character,character_list,follow}.py`
- `app/services/character/follow.py`, `app/services/character/character_list.py`
- `alembic/versions/017_character_profile_fields.py`
- [ADR-0003 ERD v2](ADR-0003-erd-v2-restructure.md)(구 `is_online` 신설), [ADR-0004 Denormalized Counters](ADR-0004-denormalized-counters.md)(구 `total_follower` 캐시)

# Open Questions

- 없음.
