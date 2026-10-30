---
schema_version: "llmwiki-1.0"
id: "ADR-0001"
type: "decision"
title: "Member Identity Persistence — DB-backed Login, Real PK as JWT sub"
description: "Social login upserts a Member row and issues the real DB primary key as the JWT subject, replacing the old stateless provider-sub hash"
status: "current"
owners:
  - "TBD"
tags:
  - "auth"
  - "member-id"
  - "oauth"
applies_to:
  - "app/api/routes/auth.py"
  - "app/services/member/upsert.py"
  - "app/services/auth/jwt_tokens.py"
  - "app/models/member/member.py"
  - "app/models/member/member_social_auth.py"
source_refs:
  - kind: "raw"
    path: "llmwiki/raw/2026-07-09-backend2-reconstruction-and-phase-a.md"
related_docs:
  - "ADR-0002-hybrid-session-tokens.md"
  - "../domains/auth-domain.md"
verification: "corroborated"
created_at: "2026-07-09"
updated_at: "2026-10-30"
review_after: "2027-01-09"
---
# Context

구 백엔드에서 이관된 `/api/v1/auth/apple`·`/google`은 DB를 전혀 쓰지 않는 stateless 방식이었다. provider의 `sub` claim을 `SHA-256(sub)[:4]`로 해싱해 32비트 `member_id`를 즉석에서 만들고, JWT만 발급한 뒤 Member 행을 만들지 않았다. Phase A에서 follow·like·credit·conversation을 구현하면서 이 방식이 더 이상 성립하지 않게 됐다.

# Problem

Phase A의 쓰기 엔드포인트는 전부 `member_id`를 외래키(`member.id`)로 참조한다. Member 행이 DB에 없으면 `character_follow`·`shorts_like`·`credit_history`·`chatting_room` 삽입이 FK 제약 위반으로 실패한다. 즉 로그인은 동작하는 듯 보여도 그 위에 얹힌 기능이 하나도 성립하지 못한다.

# Decision Constraints

- 프론트(iOS)의 기존 응답 계약(`access_token`·`is_new_user`·`member`)을 깨지 않아야 한다.
- 이메일은 Apple private relay이거나 부재할 수 있어 안정적 식별 키로 부적합하다.
- member_id는 서로 다른 사용자 간 유일해야 한다.

# Decision

소셜 로그인 시 `(social_type, provider sub)`를 키로 Member와 `member_social_auth`를 upsert하고, **실제 DB PK**(`member.id`)를 JWT의 `sub`로 발급한다.

- 식별 키는 `member_social_auth.social_account = provider sub`이며 `UNIQUE(social_type, social_account)`로 강제한다.
- 이메일은 식별 키가 아니라 `member.email` 속성으로만 저장한다.
- `is_new_user`는 upsert 결과(첫 생성 시 true)로 정확히 반환한다.
- 동시 첫 로그인 경합은 `IntegrityError`를 잡아 재조회한다(멱등).

# Decision Rationale

- follow·like·credit·conversation이 모두 "회원이 DB에 실재한다"를 전제하므로, 로그인이 그 전제를 세워야 한다.
- provider가 검증한 불변 `sub`를 키로 쓰면 계정당 단일 identity가 보장된다.
- PK는 구조적으로 유일해 해시 충돌 위험이 없다.

# Alternatives Considered

- **stateless 해시 유지**: member 행 없이 sub 해시로 member_id 파생.
- **이메일을 식별 키로 사용**: `member_social_auth.social_account`에 이메일 저장.

# Why Alternatives Are Not Selected Now

stateless 해시는 32비트 공간이라 생일 역설상 약 7.7만 명에서 서로 다른 사용자가 같은 member_id를 갖는 충돌이 50% 확률로 발생하고, member 행이 없어 FK가 성립하지 않는다. 이메일 키는 부재·변경·relay 문제로 불안정하다.

# Evidence

- `app/services/member/upsert.py`의 `get_or_create_social_member`가 upsert + 경합 방어를 구현한다.
- `app/api/routes/auth.py`의 `_login`이 upsert → `create_access_token(member.id)` → 커밋 흐름을 구성한다.
- 마이그레이션 `010_auth_persistence`가 `member.email`과 `UNIQUE(social_type, social_account)`를 추가한다.

# Accepted Downsides And Technical Debt

- 구 방식의 해시 기반 토큰은 전환 후 무효가 되어 앱에서 1회 재로그인이 필요하다(pre-production이라 수용).
- 서로 다른 소셜 계정이 같은 이메일로 두 member를 만들 수 있다(식별은 sub 기준이므로 의도된 동작). 이메일 병합이 요구되면 별도 설계가 필요하다.

# Must Preserve

- JWT `sub`는 `member.id`(실제 PK)다. 매 요청 인증은 이 값을 그대로 읽으며 DB 세션 조회를 하지 않는다(stateless 유지).
- 응답 계약에서 `access_token`·`is_new_user`·`member` 필드는 유지한다.

# Reconsider When

- 이메일 기반 계정 병합이 제품 요구사항이 될 때.
- 탈퇴한 회원의 잔여 토큰 처리 정책이 필요할 때. 탈퇴는 회원 행을 지우고 거래 당사자만 남긴다([ADR-0034](ADR-0034-trade-party-and-withdrawal-retention.md)). 같은 번호로 새 회원이 생기지는 않는다.

# Related Code And Documents

- `app/services/member/upsert.py`, `app/api/routes/auth.py`
- [ADR-0002 Hybrid Session Tokens](ADR-0002-hybrid-session-tokens.md)
- [Auth Domain](../domains/auth-domain.md)
- `docs/login-comparison.html` — 과거/현행 로그인 상세 대조

# Open Questions

없음.
