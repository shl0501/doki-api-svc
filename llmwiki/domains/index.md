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
updated_at: "2026-09-27"
---
# Domains

도메인별 규칙·불변식·맥락이다.

- [Morning Call Domain](morning-call.md) — 시간대별 반복 모닝콜, PostgreSQL Outbox, 만료되는 기기 발송과 멱등 통화 수락 규칙.

- [Auth Domain](auth-domain.md) — 소셜 로그인, 회원 식별, JWT 액세스·리프레시 토큰, optional/required 인가 규칙.
- [Credit Commerce Domain](credit-commerce.md) — 크레딧 lot·무료 만료·상품 구매·환불·paid 콘텐츠 권한의 운영 불변식.
- [Content Access Domain](content-access.md) — `ALL`·`ADULT` 캐릭터 등급과 본인인증 회원의 목록·조회·대화·구매 인가 규칙.

아직 문서화되지 않은 도메인(character·shorts·gallery·conversation)의 표면 계약은 `docs/api-spec.html`과 `docs/erd.html`에 있고, 관련 결정은 [Decisions](../decisions/index.md)에 있다. Phase B 착수 시 필요한 도메인 문서를 추가한다.
