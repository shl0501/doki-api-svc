---
schema_version: "llmwiki-1.0"
id: "RAW-PROFILE-CARD-20261004-001"
type: "raw"
title: "Register Yoon Chaerin, Apply Stage Chats, Profile Card, and Locale-ready Content"
description: "Request to register the idol character, apply the pre-meeting chat to six characters, add TMI-style profile data with a profile card, and keep content changeable from the backend with English and Japanese support"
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
  - "../decisions/ADR-0028-interactive-stage-story.md"
verification: "corroborated"
created_at: "2026-10-04"
updated_at: "2026-10-04"
ingested_into:
  - "../decisions/ADR-0029-character-profile-card-and-content-locale.md"
  - "../decisions/ADR-0028-interactive-stage-story.md"
---
# Register Yoon Chaerin, Apply Stage Chats, Profile Card, and Locale-ready Content

## Raw Input

사용자는 윤채린의 이야기를 팬사인회에서 만나는 것으로 바꾸게 했다. 한 단계는 약속을 잡고 밤 길거리에서 만나는 느낌, 한 단계는 연습실을 원했다. 그 뒤 "윤채린이라는 캐릭터를 등록을 하고, 기존 5명 + 윤채린해서 카톡화면 적용하고, 각 캐릭터의 tmi랑 뭐 그런것도 적용하고, 그거에 맞춰서 웹, 앱의 프로필 카드 화면도 한번 작성해봐"라고 지시했다.

작업 중에 "카톡화면도 db나 백엔드만 건들면 바뀔 수 있게 해놓고, 영어나 일본어 지원도 가능하게 해야해"라고 덧붙였다.

## Agent Notes

윤채린은 사진·영상·음성이 없어 내린 채로 등록했다. 만남 전 이야기는 사진 패널 없이 글만 실었다. 프로필 항목과 TMI 는 기획 문서(`outputs/challenge-immersion-preview`)의 값을 옮겼다. TMI 네 줄은 순서대로 0~3단계에 열리게 했다. 기존 다섯 명의 첫 줄은 원래 공개돼 있던 `tmi` 다.

영어·일본어 번역문은 이번에 넣지 않았다. 언어별로 실을 수 있는 구조와 한국어 폴백만 만들었다.

## Required Follow-up

윤채린의 사진·영상·음성·chat-svc 챕터, 영어·일본어 번역문, 탐색·목록의 번역 읽기가 남았다.
