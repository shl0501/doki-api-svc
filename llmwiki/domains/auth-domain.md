---
schema_version: "llmwiki-1.0"
id: "DOMAIN-AUTH-001"
type: "domain"
title: "Auth Domain"
description: "Social login, member identity, JWT access and refresh tokens, and the optional/required auth split"
status: "draft"
owners:
  - "TBD"
tags:
  - "auth"
  - "domain"
applies_to:
  - "app/api/routes/auth.py"
  - "app/api/routes/members.py"
  - "app/services/auth"
  - "app/services/member"
  - "app/api/deps.py"
source_refs:
  - kind: "raw"
    path: "llmwiki/raw/2026-07-09-backend2-reconstruction-and-phase-a.md"
related_docs:
  - "../decisions/ADR-0001-member-identity-persistence.md"
  - "../decisions/ADR-0002-hybrid-session-tokens.md"
verification: "corroborated"
created_at: "2026-07-09"
updated_at: "2026-09-27"
review_after: "2027-01-09"
---
# Auth Domain

인증·회원 식별·토큰·요청 인가를 다루는 도메인이다.

## Login

- `POST /api/v1/auth/apple`·`/google` — provider ID 토큰을 OIDC 검증한 뒤 `(social_type, sub)`로 Member를 upsert하고 access + refresh 토큰을 반환한다. 상세 결정은 [ADR-0001](../decisions/ADR-0001-member-identity-persistence.md).
- `POST /api/v1/auth/kakao` — 네이티브 SDK의 access token을 검증한다. `POST /api/v1/auth/kakao/code`는 웹 authorization code를 서버 보관 REST API key로 access token에 교환한 뒤 같은 로그인 흐름을 사용한다.
- `POST /api/v1/auth/guest` — `member.status='guest'` 회원을 만들고 토큰을 발급한다. 현재 사용량 제한·기기 dedup은 없다(Phase B).
- `POST /api/v1/auth/refresh` — 리프레시 토큰을 회전한다(옛 토큰 무효). 상세는 [ADR-0002](../decisions/ADR-0002-hybrid-session-tokens.md).

## Identity Invariants

- JWT `sub`는 `member.id`(실제 PK)다.
- 소셜 identity 키는 `member_social_auth (social_type, social_account=sub)`이며 `UNIQUE`다.
- 이메일은 식별 키가 아니라 `member.email` 속성이다.

## Token Model

- 액세스 토큰: HS256 JWT, 검증은 서명·만료만(DB 조회 없음). 현재 수명 7일(단축은 하드닝 과제).
- 리프레시 토큰: 불투명 문자열, `auth_session`에 sha256 해시만 저장, TTL은 `JWT_REFRESH_TTL_DAYS`(기본 14일)이고 access 토큰 수명보다 길어야 하며, 회전 시 옛 세션 삭제.

## Request Authorization

> ⚠️ Contradiction: 위 Token Model과 ADR-0002는 요청 시 DB 조회가 없다고 설명하지만 현재 `app/api/deps.py`의 `get_required_member_id`·`get_optional_member_id`는 `member_exists`로 회원 존재를 조회한다. 2026-09-27 모닝콜 작업에서 확인했으며, 새 API는 현행 공통 dependency를 그대로 사용한다. 인증의 기존 결정과 변경 배경은 별도 정합성 확인이 필요하다.

- `get_optional_member_id` — 토큰이 없거나 만료·손상되면 익명(`None`)으로 강등한다. 공개 조회(shorts·gallery·characters)에서 `liked=false` 등으로 동작.
- `get_required_member_id` — 토큰이 없으면 `401`. 쓰기·개인정보 엔드포인트에 사용.

## Related Decisions

- [ADR-0001 Member Identity Persistence](../decisions/ADR-0001-member-identity-persistence.md)
- [ADR-0002 Hybrid Session Tokens](../decisions/ADR-0002-hybrid-session-tokens.md)
