---
schema_version: "llmwiki-1.0"
id: "RAW-ANDROID-ADULT-CONTENT-20261021-001"
type: "raw"
title: "Android Identity-locked Adult Content and All Characters"
description: "Product directive to show adult-rated characters, shorts and posts to Android as identity-locked items, and to list every character on Android like the web"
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
  - "content-access"
  - "android"
related_docs:
  - "../domains/content-access.md"
  - "../contracts/CONTRACT-0002-explore-feed.md"
verification: "corroborated"
created_at: "2026-10-21"
updated_at: "2026-10-21"
ingested_into:
  - "../domains/content-access.md"
  - "../contracts/CONTRACT-0002-explore-feed.md"
---
# Android Identity-locked Adult Content and All Characters

이 문서는 2026-10-21 대표 지시(안드로이드 성인 캐릭터 잠금 노출·모든 캐릭터 노출)의 원문 근거다.

## Raw Input

- 성인 등급 캐릭터를 안드로이드 목록에 잠금 카드로 보인다. 누르면 설명 후 앱 안 KCP 본인인증으로 보내고,
  인증된 성인이면 열린다. 콘텐츠는 노출 의상·코스프레 수준이고 노출·성행위는 없다.
- 심사 회피용 토글이 아니다. 심사에 올리는 안드로이드 빌드에서도 그대로 보인다. 스위치는 공개 시점만 정한다.
- 숏츠·게시글도 웹과 같게: 성인 편은 본인인증 전 회원에게 잠긴 채(원본 없이 흐린 사본만), 인증 성인에게 열린다.
- 안드로이드에도 웹처럼 모든 캐릭터(켜지 않은 캐릭터·탐색 영상 없는 캐릭터)를 띄운다. 스위치로 바로 끌 수 있게.
- 화면에는 나이 숫자나 "성인" 문구를 쓰지 않는다. 자물쇠 아이콘과 "본인인증을 하면 만날/볼 수 있어요" 만.
- iOS 는 지금처럼 성인 콘텐츠를 숨긴다. 웹은 바꾸지 않는다.
- 안드로이드 본인인증 진입점은 iOS 와 따로 켠다(`android.identity_verification`).

## Measured Before

dev 에서 같은 게스트 토큰으로 `GET /api/v1/shorts?limit=50` 이 웹 50편(성인 27편 포함), 안드로이드 26편(전체 이용가만),
iOS 13편이었다. 차이는 성인 등급 필터 하나다 — 숏츠 피드는 원래 `is_active` 만 보고 `hidden_ids` 는 보지 않는다.
