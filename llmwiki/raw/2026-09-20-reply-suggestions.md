---
schema_version: "llmwiki-1.0"
id: "RAW-REPLY-SUGGESTIONS-20260920"
type: "raw"
title: "Continuous Reply Suggestions"
description: "User intent and service ownership for suggestions after every character response"
status: "archived"
source_layer: "raw"
event_type: "intent"
sensitivity: "normal"
synthesis_status: "ingested"
owners:
  - "johnhuh619"
tags:
  - "chat"
  - "raw"
related_docs:
  - "../contracts/CONTRACT-0004-reply-suggestions.md"
verification: "corroborated"
created_at: "2026-09-20"
updated_at: "2026-09-20"
ingested_into:
  - "../contracts/CONTRACT-0004-reply-suggestions.md"
---
# Continuous Reply Suggestions

## Raw Input

사용자는 점수를 얻기 좋은 사용자 발화 세 개를 추천하고, 오프닝뿐 아니라 캐릭터 대화가 끝날
때마다 제공하도록 요청했다. 품질과 속도를 함께 고려해 Gemini Flash-Lite를 먼저 사용하고
DeepSeek 비교는 후속으로 진행하기로 했다. 계획과 초안의 직접 검토 및 구현을 요청했다.

## Agent Notes

생성·저장·콘텐츠 pin은 chat-svc, public 인증·turnId 해석은 api-svc가 맡는다. 추천 요청은
대화 admission을 수행하지 않아야 하며, 추천 선택은 입력창만 채운다. 기존 회원 인증을 재사용하고
개발용 로그인 우회를 새로 만들지 않는다. 운영 활성화와 실제 품질 실측은 코드 구현과 구분한다.
