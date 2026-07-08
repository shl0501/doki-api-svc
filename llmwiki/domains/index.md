---
schema_version: "llmwiki-1.0"
type: "index"
title: "Domains"
description: "Router for backend2 domain knowledge"
status: "current"
owners:
  - "TBD"
tags:
  - "index"
  - "domain"
verification: "corroborated"
created_at: "2026-07-09"
updated_at: "2026-07-09"
---
# Domains

도메인별 규칙·불변식·맥락이다.

- [Auth Domain](auth-domain.md) — 소셜 로그인, 회원 식별, JWT 액세스·리프레시 토큰, optional/required 인가 규칙.

아직 문서화되지 않은 도메인(character·shorts·gallery·conversation·credit)의 표면 계약은 `docs/api-spec.html`과 `docs/erd.html`에 있고, 관련 결정은 [Decisions](../decisions/index.md)에 있다. Phase B 착수 시 필요한 도메인 문서를 추가한다.
