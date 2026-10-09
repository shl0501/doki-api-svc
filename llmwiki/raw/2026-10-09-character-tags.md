---
schema_version: "llmwiki-1.0"
id: "RAW-CHARACTER-TAGS-20261009-001"
type: "raw"
title: "Character hashtags moved into the profile card table"
description: "User request to store per-locale character hashtags in the DB and serve them from explore and profile with Korean fallback"
status: "archived"
source_layer: "raw"
event_type: "intent"
sensitivity: "normal"
synthesis_status: "ingested"
owners:
  - "TBD"
tags:
  - "character"
  - "profile"
  - "locale"
related_docs:
  - "../decisions/ADR-0029-character-profile-card-and-content-locale.md"
verification: "corroborated"
created_at: "2026-10-09"
updated_at: "2026-10-09"
ingested_into:
  - "../decisions/ADR-0029-character-profile-card-and-content-locale.md"
---
# Character hashtags moved into the profile card table

## Raw Input

- 사용자는 캐릭터 해시태그를 api-svc DB로 옮기라고 했다. 클라이언트(웹·iOS·Android)는 API의 `tags`(최대 4개)로 `#칩`을 그리고, 비어 있으면 한국어 `hobby`에서 낱말을 뽑아 대신 쓴다.
- 조사 결과 `GET /api/v1/explore`의 `tags`는 탐색 영상의 media_tag였고 실제로는 늘 비어 있었다. 탐색은 언어를 고르지 않았다.
- 요청 범위는 프로필 카드에 nullable JSON `tags`와 CHECK, 캐릭터마다 언어별 4개 태그 초안, 로더 검증, 탐색·프로필 응답, 테스트였다. 태그는 성격·분위기·관심사만 담고 외모·몸·나이·성적인 낱말은 쓰지 않는다.

## Agent Notes

- 초안은 프로필 카드가 있는 8명 × 4개 언어 32장이다. 카드가 없는 내린 캐릭터 유이·정다은은 넣지 않았다.
- 12자 제한은 코드 포인트 기준이라 데바나가리 결합 문자가 길이를 먹는다. 힌디어 낱말 몇 개를 짧은 표현으로 바꿨다.
- 로컬 커밋만 했고 push·배포·운영 적재는 하지 않았다.
