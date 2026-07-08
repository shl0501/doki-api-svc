---
schema_version: "llmwiki-1.0"
id: "RAW-BACKEND2-20260709-001"
type: "raw"
title: "backend2 reconstruction and Phase A session"
description: "Raw capture of the backend2 rebuild, ERD v2 redesign, login persistence transition, and Phase A CRUD API implementation"
status: "archived"
source_layer: "raw"
event_type: "decision"
sensitivity: "normal"
synthesis_status: "ingested"
owners:
  - "TBD"
tags:
  - "llmwiki"
  - "raw"
  - "backend2"
  - "phase-a"
related_docs:
  - "../decisions/ADR-0001-member-identity-persistence.md"
  - "../decisions/ADR-0002-hybrid-session-tokens.md"
  - "../decisions/ADR-0003-erd-v2-restructure.md"
  - "../decisions/ADR-0004-denormalized-counters.md"
verification: "corroborated"
created_at: "2026-07-09"
updated_at: "2026-07-09"
ingested_into:
  - "../decisions/ADR-0001-member-identity-persistence.md"
  - "../decisions/ADR-0002-hybrid-session-tokens.md"
  - "../decisions/ADR-0003-erd-v2-restructure.md"
  - "../decisions/ADR-0004-denormalized-counters.md"
---
# backend2 reconstruction and Phase A session

이 문서는 backend2 재구축 세션(2026-07)에서 나온 durable decision들의 원문 근거다. 전체 transcript가 아니라 결정 신호만 압축했다.

## Raw Input

구 백엔드(`C:\2025_proj\sm-dokiliabs\backend`)의 재사용 가능한 모듈을 uv + FastAPI 기반 backend2로 이관하고, 제품 계획 변경에 맞춰 스키마와 API를 재설계했다. 세션에서 사용자와 함께 확정한 결정:

- **제품 v1 콘텐츠 확정**: 프로필, 쇼츠, 탐색(스와이프), 영상통화, 채팅. 피드(feed/post)는 범위에서 제외.
- **ERD v2**: post 3종·video_chatting_history 삭제, shorts·shorts_like·auth_session 신설, 채팅과 영상통화가 chatting_history 하나의 로그를 공유(통화 마커 시스템 메시지), 프로필 갤러리는 기존 gallery 재활용. 테이블명 오타 `vedio_chatting`을 `video_chatting`으로 정정. 마이그레이션 009로 반영.
- **로그인 DB 영속화**: 구 백엔드는 provider sub 해시로 member_id를 만들고 DB를 쓰지 않는 stateless 방식이었음. follow·like·credit·conversation의 FK 전제를 세우기 위해 Member를 DB에 upsert하고 실제 PK를 발급하도록 전환. 마이그레이션 010.
- **리프레시 토큰**: auth_session 테이블에 해시 저장, 회전 방식 도입. 액세스 토큰은 stateless JWT 유지(하이브리드).
- **Phase A**: 인프라-light CRUD API 16종(24 라우트) 구현. chat 파이프라인·IAP·미디어 서빙은 Phase B로 유보.
- **카운터 전략**: shorts.like_count·character.total_follower는 원자적 델타 UPDATE + coalesce, gallery는 매 조회 COUNT.
- **인증 dep 분리**: 공개 조회는 optional(만료 토큰 익명 강등), 쓰기·개인정보는 required(401).

## Agent Notes

- `event_type`: decision (다수의 durable architecture/product 결정).
- 개발 방식: 서브에이전트 태스크별 구현 → 스펙 준수 리뷰 → 품질 리뷰 → 최종 통합 리뷰.
- 리뷰에서 잡은 주요 결함: total_follower NULL→500, 카운터 드리프트, messages 오래된 것만 반환(최근순+커서로 수정), optional 인증 만료 토큰 401, gallery_like·user_credit UNIQUE 부재.
- 산출물 문서: `docs/erd.html`, `docs/erd-diagram.html`, `docs/schema.sql`, `docs/api-spec.html`, `docs/implementation-status.html`, `docs/login-comparison.html`, `docs/superpowers/`.

## Required Follow-up

- Phase B 착수 시 대화방(chatting_room) 부트스트랩·chat 파이프라인·IAP·미디어 서빙 문서화.
- 리프레시 토큰 재사용 탐지, 액세스 토큰 수명 단축은 미반영(하이브리드 하드닝).
- synthesis 완료: ADR-0001~0004에 반영됨.
