---
schema_version: "llmwiki-1.0"
id: "ADR-0003"
type: "decision"
title: "ERD v2 — Product-driven Schema Restructure"
description: "Feed removed, shorts as a dedicated table, chat and video call share one log, profile gallery reuses the gallery domain"
status: "current"
owners:
  - "TBD"
tags:
  - "schema"
  - "erd"
  - "migration"
applies_to:
  - "app/models"
  - "alembic/versions/009_erd_v2.py"
source_refs:
  - kind: "raw"
    path: "llmwiki/raw/2026-10-30-call-end-marker-every-close.md"
  - kind: "raw"
    path: "llmwiki/raw/2026-07-09-backend2-reconstruction-and-phase-a.md"
related_docs:
  - "ADR-0004-denormalized-counters.md"
  - "ADR-0011-character-profile-fields.md"
  - "../domains/index.md"
verification: "corroborated"
created_at: "2026-07-09"
updated_at: "2026-10-30"
review_after: "2027-01-09"
---
# Context

제품 v1 콘텐츠가 프로필·쇼츠·탐색(스와이프)·영상통화·채팅으로 확정되면서 피드(feed/post)가 범위에서 빠졌다. 이관된 스키마는 피드 중심(post 3종)이었고, 채팅·통화가 분리돼 있었다.

# Problem

이관 스키마를 제품 v1에 맞게 재정렬해야 한다. 피드 제거, 쇼츠 저장 구조, 채팅과 영상통화의 관계, 프로필 하단 사진첩을 어떻게 모델링할지 결정이 필요하다.

# Decision Constraints

- iOS 프론트(`frontend2`)의 화면 구조에 스키마가 1:1로 대응해야 한다.
- 영상통화는 실시간 WebRTC가 아니라 채팅 응답 영상을 재생하는 방식이다(통화 = 채팅 + 영상 재생 UI).
- 통화 시작/종료가 로그에 "12:45 통화 시작" 구분선으로 보여야 한다.

# Decision

- **피드 제거**: `post`·`post_like`·`post_media` 삭제.
- **쇼츠 전용 테이블**: `shorts` + `shorts_like` 신설(캐릭터 영상 1개, caption·sound·카운터).
- **채팅·통화 통합 로그**: `chatting_history` 하나가 채팅+통화를 공유. 통화 시작/종료는 `sender_type='system'`, `message_type='call_start'|'call_end'` 시스템 마커 행으로 삽입하고 `video_chatting_id`로 세션과 연결한다. 통화가 어느 길로 끝나든 `call_end` 를 하나 남긴다(ADR-0020). 목록에서 지운 방(`hidden_at`)은 회원·캐릭터 행이 새로 생겨야 다시 보이고, 시스템 마커로는 되살아나지 않는다([raw](../raw/2026-10-30-call-end-marker-every-close.md)). `video_chatting_history`는 삭제.
- **프로필 갤러리**: 기존 `gallery`·`gallery_media`·`gallery_like`를 인스타그램 게시글형 사진첩으로 정식 편입(`caption`·`created_at` 추가, 사진은 `content_order` 순).
- **프로필 고정 슬롯**: `character_media`의 기존 `usage_type`('avatar'|'banner'|'profile_video')·`content_order` 재사용.
- **테이블명 오타 정정**: `vedio_chatting` → `video_chatting`(마이그레이션 009의 rename).
- **신규**: `auth_session`(리프레시 세션), `character.is_online`.

# Decision Rationale

- 피드가 빠지면 post 재사용 근거가 사라지므로 쇼츠 전용 테이블이 제품↔스키마 1:1로 명확하다.
- 통화가 채팅 로그를 공유하면 단일 테이블 커서 페이지네이션으로 시간순 로그가 한 쿼리에 완성되고, 클라는 `message_type`만 보고 구분선을 렌더한다.
- gallery는 v1에서 미사용이었으므로 프로필 사진첩으로 재활용하는 것이 신규 테이블을 아끼는 선택이다.

# Alternatives Considered

- 쇼츠를 `post.type='shorts'`로 유지(피드와 공용).
- 통화 로그를 `video_chatting_history` 별도 테이블로 유지.
- 프로필 사진을 `character_media`만으로 처리.

# Why Alternatives Are Not Selected Now

피드가 제거되므로 post 공용 구조는 죽은 컬럼(visibility 등)을 남긴다. 통화 로그를 분리하면 채팅방과 통화방이 로그를 합성해야 해 커서 페이지네이션이 복잡해진다. 프로필은 고정 슬롯(아이콘·배경)과 게시글형 갤러리의 성격이 달라 `character_media`와 `gallery`로 분리하는 것이 맞다.

# Evidence

- 마이그레이션 `009_erd_v2`가 삭제·신설·rename·컬럼 추가를 반영한다(post·video_chatting_history의 행 데이터는 영구 삭제, downgrade는 스키마만 복원).
- `docs/erd.html`, `docs/erd-diagram.html`, `docs/schema.sql`이 v2 스키마(26 테이블)를 문서화한다.

# Accepted Downsides And Technical Debt

- 마이그레이션 009는 post·video_chatting_history 행 데이터를 영구 삭제한다(의도된 결정, 신규 배포라 데이터 없음).
- 통화 로그를 chatting_history에 넣으면서 `chatting_room ↔ chatting_history` 순환 FK가 남아 테스트 teardown에 SAWarning이 뜬다(`use_alter` 정리는 후속).

# Must Preserve

- 통화 마커는 `sender_type='system'` + `message_type='call_start'|'call_end'` 규약을 유지한다.
- 쇼츠 좋아요·프로필 갤러리 좋아요는 각 UNIQUE 제약(`shorts_like`, `gallery_like`)을 유지한다.

# Reconsider When

- 댓글 기능이 확정될 때(현재 shorts.comment_count는 집계값만, 댓글 테이블은 2차).
- 실시간 WebRTC 통화가 도입될 때(현재 통화 = 채팅 응답 영상 재생).

# Related Code And Documents

- `alembic/versions/009_erd_v2.py`, `app/models`
- `docs/erd.html`, `docs/schema.sql`
- [ADR-0004 Denormalized Counters](ADR-0004-denormalized-counters.md)

# Open Questions

없음.
