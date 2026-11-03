---
schema_version: "llmwiki-1.0"
id: "RAW-HONG-KONG-CANTONESE-LOCALE-20261103-001"
type: "raw"
title: "Hong Kong Cantonese account locale zh-HK and content locale yue"
description: "User request to open Hong Kong Cantonese (zh-HK account, yue content) with profile cards, stage stories and English terms fallback"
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
  - "voice-svc"
related_docs:
  - "../decisions/ADR-0023-account-content-locale.md"
  - "../decisions/ADR-0025-character-voice-language.md"
  - "../decisions/ADR-0029-character-profile-card-and-content-locale.md"
verification: "corroborated"
created_at: "2026-11-03"
updated_at: "2026-11-03"
ingested_into:
  - "../decisions/ADR-0023-account-content-locale.md"
---
# Hong Kong Cantonese account locale zh-HK and content locale yue

## 요청

2026-11-03 사용자는 홍콩 사용자용 캐릭터 챗을 열기 위해 chat-svc 의 광둥어 콘텐츠 지원과 함께 api-svc 의 `zh-HK` 마이그레이션을 진행하라고 요청했다. 캐릭터 중문 이름은 李瑞妍·朴世羅·李夏恩·韓素敏·徐智安·南圭麗·姜夏琳·韓知雨·尹瑞琳·鄭多溫으로 확정했다.

## 결정과 범위

- 계정 언어는 `zh-HK`, 콘텐츠 언어는 `yue` 다. `yue` 는 chat-svc 콘텐츠 언어와 voice-svc Voice 언어와 같은 토큰이다.
- `176_locale_zh_hk` 가 회원·프로필 카드·인트로 패널 CHECK 를 넓히고 특별행동 탭 이름에 광둥어를 넣는다. 141·142 와 같은 모양이며 운영자가 적은 문구는 덮지 않는다. 광둥어 설정이나 콘텐츠가 남아 있으면 downgrade 를 거절한다.
- 프로필 카드와 만남 전 이야기는 배포 잡이 읽는 `data/character_profile_cards.json`·`data/approved_stage_stories.json` 에 `yue` 항목으로 넣었다. 원문은 영어판이다.
- 광둥어 약관은 법무 검토 전이라 만들지 않았다. 지원하는 비한국어 계정 언어에 약관이 없으면 한국어 대신 영어 GLOBAL 문서를 먼저 보여 준다. 지원하지 않는 언어는 기존대로 한국어 KR 로 떨어진다.
- dev 의 캐릭터 음성 묶음에는 `yue` Voice 10개가 이미 연결돼 있다(2026-11-03, `character_voice_language`).
