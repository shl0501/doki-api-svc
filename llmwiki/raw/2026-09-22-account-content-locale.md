---
schema_version: "llmwiki-1.0"
id: "RAW-ACCOUNT-CONTENT-LOCALE-20260922-001"
type: "raw"
title: "Account Content Locale Persistence"
description: "User decision to persist content language per account and apply it only to new chat runs"
status: "archived"
source_layer: "raw"
event_type: "intent"
sensitivity: "normal"
synthesis_status: "ingested"
owners:
  - "TBD"
tags:
  - "member"
  - "locale"
related_docs:
  - "../decisions/ADR-0023-account-content-locale.md"
verification: "corroborated"
created_at: "2026-09-22"
updated_at: "2026-09-22"
ingested_into:
  - "../decisions/ADR-0023-account-content-locale.md"
---
# Account Content Locale Persistence

## Raw Input

사용자는 언어를 계정마다 기억해야 한다고 확인했고, api-svc 설정 저장 부분을 계획하여 구현하도록 요청했다. 설정 변경은 새 대화부터 적용하고 진행 중인 대화는 기존 언어를 유지한다. 서브에이전트 모델은 이전과 같은 `opencode-go/mimo-v2.6-flash`를 지정했다.

## Agent Notes

chat-svc는 run.locale과 언어별 콘텐츠 membership을 이미 지원한다. api-svc Member에는 콘텐츠 언어가 없었고 `_open_run`이 보내는 session body에도 locale이 없었다. 따라서 계정 저장과 신규 run 생성 직전 전달을 추가한다. 앱 UI·일본어 콘텐츠 저작·운영 배포는 이 요청의 구현 범위에 포함하지 않는다.

## Required Follow-up

앱 설정 화면은 preferences PATCH를 호출하고 로그인 뒤 members/me로 저장값을 읽어야 한다. 운영에서는 chat-svc locale 지원을 먼저 배포하고 api-svc migration을 적용한 뒤 서버를 교체한다.
