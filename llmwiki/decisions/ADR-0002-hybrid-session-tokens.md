---
schema_version: "llmwiki-1.0"
id: "ADR-0002"
type: "decision"
title: "Hybrid Session Tokens — Stateless Access JWT + Stateful Refresh"
description: "Access token stays a stateless HS256 JWT; refresh tokens are opaque, hash-stored in auth_session, and rotated on use"
status: "current"
owners:
  - "TBD"
tags:
  - "auth"
  - "jwt"
  - "refresh-token"
applies_to:
  - "app/services/auth/jwt_tokens.py"
  - "app/services/auth/refresh_tokens.py"
  - "app/api/deps.py"
  - "app/models/member/auth_session.py"
source_refs:
  - kind: "raw"
    path: "llmwiki/raw/2026-07-09-backend2-reconstruction-and-phase-a.md"
related_docs:
  - "ADR-0001-member-identity-persistence.md"
  - "../domains/auth-domain.md"
verification: "corroborated"
created_at: "2026-07-09"
updated_at: "2026-10-30"
review_after: "2027-01-09"
---
# Context

로그인이 DB 영속화로 전환되면서(ADR-0001) 토큰 발급 정책도 정해야 했다. 명세에 `POST /auth/refresh`가 요구됐고, 제대로 된 리프레시(회전·폐기)는 서버 상태를 필요로 한다.

# Problem

액세스 토큰을 stateless로 두면 만료 전 폐기가 불가능하다. 그렇다고 매 요청마다 세션을 조회하면 stateless의 확장성 이점을 잃는다. 두 요구(무상태 검증 + 폐기 가능성)를 어떻게 양립시킬지 정해야 한다.

# Decision Constraints

- 매 API 요청 인증은 DB 조회 없이 서명·만료만으로 끝나야 한다.
- 리프레시는 회전(옛 토큰 무효화)이 가능해야 한다.
- 리프레시 토큰 원문을 DB에 저장하지 않는다.

# Decision

**하이브리드**: 짧게 쓸 stateless 액세스 JWT + 서버에 저장되는 stateful 리프레시 토큰.

- 액세스 토큰: HS256 JWT, `sub=member.id`, `type=access`. `decode_access_token`이 서명·`exp`·`iss`·`type`만 검증하고 DB를 조회하지 않는다. `iss`는 앱 이름이 아니라 `JWT_ISSUER`(기본 `ping`)다. 이 값을 바꾸면 발급된 access 토큰이 전부 거절되고 클라이언트는 리프레시로 다시 받는다(ADR-0026).
- 리프레시 토큰: `secrets.token_urlsafe(48)` 불투명 문자열. `auth_session`에 **sha256 해시만** 저장하고 원문은 클라이언트에만 있다. TTL은 `JWT_REFRESH_TTL_DAYS`(기본 14일)다.
- 회전: `rotate_session`이 옛 세션을 삭제하고 새 토큰을 발급한다 → 옛 토큰은 즉시 무효. 찾기와 삭제는 `DELETE … RETURNING` 한 문장이라 같은 토큰으로 동시에 와도 하나만 성공하고 나머지는 401 이다.
- `auth_session`은 `/auth/refresh`에서만 접근하며 매 API 요청에서 조회하지 않는다.

# Decision Rationale

- stateless JWT는 만료 전 폐기가 불가능하므로, 폐기·회전 능력을 서버에 저장된 리프레시 토큰에 둔다.
- 이것이 표준 권장 패턴이다: 짧은 stateless 액세스 + 폐기 가능한 stateful 리프레시(OAuth 2.0 RFC 6749, JWT access token RFC 9068, Security BCP RFC 9700의 회전·재사용 탐지 권고).

# Alternatives Considered

- **액세스 JWT만, 리프레시 없음**: 완전 stateless.
- **self-contained JWT 리프레시**: 저장 없는 리프레시.
- **불투명 액세스 + introspection**: 완전 stateful 액세스.

# Why Alternatives Are Not Selected Now

리프레시 없는 방식은 폐기가 불가능해 액세스 수명을 짧게 못 가져간다. self-contained 리프레시는 폐기·재사용 탐지가 안 돼 리프레시엔 비권장이다. introspection 방식은 매 요청 DB 조회가 필요해 무상태 이점을 잃는다.

# Evidence

- `app/services/auth/refresh_tokens.py`의 `generate/hash/issue/rotate_session`.
- `app/api/deps.py`의 `get_required_member_id`가 DB 조회 없이 JWT만 디코드한다.
- 마이그레이션 `010`이 `auth_session`을 생성(009에서 이미 정의, 010에서 인덱스·유니크 보강).

# Accepted Downsides And Technical Debt

- **액세스 토큰 수명이 7일로 길다**(`jwt_expire_minutes = 60*24*7`). 하이브리드의 이상은 짧은 액세스(수분~1시간)인데, 긴 액세스는 탈취 시 폐기 못 하는 창을 남긴다 → 수명 단축이 후속 하드닝.
- **리프레시 재사용 탐지 미구현**. 회전은 하지만 소비된 토큰 재사용 시 세션 패밀리 폐기 로직이 없다(RFC 9700 권고) → Phase B 백로그.

# Must Preserve

- 매 요청 인증은 stateless(서명·만료만). auth_session을 요청 경로에서 조회하지 않는다.
- 리프레시 토큰은 원문이 아니라 sha256 해시로만 저장한다.

# Reconsider When

- 액세스 토큰 즉시 폐기가 실제 보안 요구가 될 때(액세스 수명 단축 또는 introspection 검토).
- 리프레시 토큰 탈취 대응이 필요할 때(재사용 탐지 + 세션 패밀리 컬럼 도입).

# Related Code And Documents

- `app/services/auth/refresh_tokens.py`, `app/api/deps.py`
- [ADR-0001 Member Identity Persistence](ADR-0001-member-identity-persistence.md)
- `docs/login-comparison.html` — 하이브리드 토큰 분석 포함

# Open Questions

액세스 토큰 수명을 단축할지, 언제 재사용 탐지를 도입할지는 Phase B 하드닝 결정으로 남아 있다.
