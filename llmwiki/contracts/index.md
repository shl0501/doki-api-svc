---
schema_version: "llmwiki-1.0"
type: "index"
title: "Contracts"
description: "Router for backend2 cross-boundary API and behavior contracts"
status: "current"
owners:
  - "johnhuh619"
tags:
  - "index"
  - "contract"
verification: "corroborated"
created_at: "2026-07-15"
updated_at: "2026-10-29"
---
# Contracts

경계를 넘는(서버↔클라이언트 등) 안정 계약 문서다. 계약을 바꾸는 변경은 해당 문서의
Change Guidelines를 먼저 확인한다.

- [CONTRACT-0001 Conversation Send Message](CONTRACT-0001-conversation-send-message.md) — 은퇴한 비스트림 채팅 턴 `POST /conversations/{ref}/messages`. 채팅 턴의 입구는 `messages:stream` 하나이고, 이 경로가 저장한 사진 행은 이력 GET 으로 계속 읽힌다.
- [CONTRACT-0002 Explore Feed and Swipe](CONTRACT-0002-explore-feed.md) — 탐색 탭 피드(`GET /explore`, 프로필 영상·신상·태그)와 스와이프 기록(`POST /explore/{id}/swipe`) 계약. iOS SwipeView 연동.
- [CONTRACT-0003 Conversation Turn Voice Replay](CONTRACT-0003-conversation-turn-voice-replay.md) — 커밋된 스트림 턴의 voice-svc 저장 WAV 를 중계하는 `GET /conversations/{ref}/turns/{id}/voice` 매니페스트·파트 계약.
- [CONTRACT-0005 Turn Observation Pass-through](CONTRACT-0005-turn-observation.md) — 사용자 턴에 붙는 온디바이스 카메라 관찰(계약 v1)의 api-svc 검증 규칙, chat-svc 와이어 모양, 저장하지 않는다는 불변식.
- [CONTRACT-0004 Reply Suggestions](CONTRACT-0004-reply-suggestions.md) — 확정된 opening·message 턴의 추천 발화 생성·조회와 소유권, 시간 제한·입력창 선택 동작 계약.
