---
schema_version: "llmwiki-1.0"
id: "RAW-ANDROID-QA-FEED-LOCALE-20261015-001"
type: "raw"
title: "Android QA feed localization"
description: "Apply existing authored profile translations consistently to explore and shorts character labels"
status: "archived"
source_layer: "raw"
event_type: "intent"
sensitivity: "normal"
synthesis_status: "ingested"
owners:
  - "TBD"
tags:
  - "llmwiki"
  - "raw"
  - "locale"
related_docs:
  - "../decisions/ADR-0029-character-profile-card-and-content-locale.md"
verification: "corroborated"
created_at: "2026-10-15"
updated_at: "2026-10-15"
ingested_into:
  - "../decisions/ADR-0029-character-profile-card-and-content-locale.md"
---
# Android QA feed localization

## Raw Input

Android QA에서 프로필 상세에 등록된 번역이 탐색 이름·직업과 숏츠 이름에는 반영되지 않는 것을 확인했다. 사용자는 미수정 사항도 전부 수정하도록 요청했다.

## Agent Notes

- 기존 저작 번역을 목록에도 연결하며 요청 언어 → 한국어 카드 → 정본의 칸별 폴백을 유지한다.
- 숏츠 명시 언어 쿼리는 조회에만 적용한다. 계정 언어, 콘텐츠 노출·잠금·결제 인가는 변경하지 않는다.
- 테스트는 번역이 있는 네 언어, 번역이 없는 칸·캐릭터, 회원 언어·쿼리 우선순위 및 잘못된 언어 거절을 검증한다.

## Required Follow-up

- ADR-0029에 목록 번역 계약을 반영했다. 운영 반영은 서버 배포 후 확인한다.
