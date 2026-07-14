---
schema_version: "llmwiki-1.0"
type: "index"
title: "Decisions"
description: "Router for backend2 architecture decision records"
status: "current"
owners:
  - "TBD"
tags:
  - "index"
  - "decision"
verification: "corroborated"
created_at: "2026-07-09"
updated_at: "2026-07-15"
---
# Decisions

backend2의 장기 아키텍처·제품 결정 기록(ADR)이다. 각 줄 설명을 보고 펼칠 문서를 고른다.

- [ADR-0001 Member Identity Persistence](ADR-0001-member-identity-persistence.md) — 로그인이 provider sub 해시(stateless)에서 DB upsert로 전환된 이유와, JWT sub가 실제 member PK인 규약.
- [ADR-0002 Hybrid Session Tokens](ADR-0002-hybrid-session-tokens.md) — 액세스는 stateless JWT, 리프레시는 auth_session에 해시 저장·회전하는 하이브리드 토큰 모델과 남은 하드닝.
- [ADR-0003 ERD v2 Restructure](ADR-0003-erd-v2-restructure.md) — 피드 제거·쇼츠 신설·채팅과 통화의 로그 통합·프로필 갤러리 재활용을 담은 스키마 재설계.
- [ADR-0004 Denormalized Counters](ADR-0004-denormalized-counters.md) — 캐시 카운터는 원자적 델타 UPDATE, 갤러리는 매 조회 COUNT로 나눈 이유.
- [ADR-0005 Opaque Cursor](ADR-0005-opaque-cursor.md) — 목록 페이지네이션에 Base64(JSON) 불투명 커서를 공용 모듈로 쓰는 결정.
- [ADR-0006 Pragmatic Layered](ADR-0006-pragmatic-layered.md) — route/service/model 3계층을 얇게 유지하고 repository 추상화를 두지 않는 결정.
- [ADR-0007 Character Chat Core Port](ADR-0007-character-chat-port.md) — 연구 레포의 검증된 페르소나 채팅 코어를 무의존 하이브리드 이식(lift+재작성)하고, LLM 성공 후 영속화·DEBUG 한정 dev 폴백을 규약화한 결정.
- [ADR-0008 Reply Bubble Segmentation](ADR-0008-reply-bubble-segmentation.md) — LLM 응답을 서버에서 문단 분절해 세그먼트당 행 저장 + replies[] 배열 계약으로 반환하는 결정(스트리밍 호환).
