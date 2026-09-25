---
schema_version: "llmwiki-1.0"
id: "RAW-JAPANESE-UI-LOCALE-20260923-001"
type: "raw"
title: "Japanese UI locale support"
description: "User decision to add Japanese UI selection and account-level persistence across web, iOS, and Android"
status: "archived"
source_layer: "raw"
event_type: "intent"
sensitivity: "normal"
synthesis_status: "ingested"
owners:
  - "TBD"
tags:
  - "locale"
  - "member"
  - "client"
related_docs:
  - "../decisions/ADR-0023-account-content-locale.md"
verification: "corroborated"
created_at: "2026-09-23"
updated_at: "2026-09-23"
ingested_into:
  - "../decisions/ADR-0023-account-content-locale.md"
---
# Japanese UI locale support

## Raw Input

웹·iOS·Android의 앞선 수정이 끝나면 일본어 번역도 지원한다. 회원가입에서 언어를 선택하고 로그인 계정의 UI 언어로 저장한다.

## Agent Notes

`member.preferred_locale` 허용값에 `ja-JP`를 추가해야 하며 클라이언트와 서버 배포 순서를 맞춰야 한다. 일본어 법률 문서가 발행되기 전에는 다른 언어 문서로 조용히 대체하지 않는다.

## Required Follow-up

- 일본어 법률 문서를 법률 검토 후 발행한다.
- 서버 migration 적용 뒤 일본어 선택 기능이 포함된 클라이언트를 배포한다.
