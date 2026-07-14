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
updated_at: "2026-07-15"
---
# Contracts

경계를 넘는(서버↔클라이언트 등) 안정 계약 문서다. 계약을 바꾸는 변경은 해당 문서의
Change Guidelines를 먼저 확인한다.

- [CONTRACT-0001 Conversation Send Message](CONTRACT-0001-conversation-send-message.md) — 채팅 턴 API(`POST /conversations/{ref}/messages`)의 요청/응답·에러·인증 계약과 클라이언트 배포 동기화 규칙.
