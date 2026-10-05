---
schema_version: "llmwiki-1.0"
id: "RAW-HINDI-UI-LOCALE-20261005-001"
type: "raw"
title: "Hindi UI Locale Support"
description: "Add Hindi screen translations and account-level UI preference without changing the separately pinned content and voice language"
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
created_at: "2026-10-05"
updated_at: "2026-10-05"
ingested_into:
  - "../decisions/ADR-0023-account-content-locale.md"
---
# Hindi UI Locale Support

## Raw Input

사용자는 인도 사용자를 위해 기존 영어·일본어처럼 힌디어 번역을 추가하도록 요청했다. 자리를 비우는 동안 확인이 필요한 사항은 기록하고, 독립적으로 진행 가능한 작업을 계속하라고 했다.

## Agent Notes

화면 번역과 선택·감지·계정 저장에 `hi-IN`을 추가한다. 힌디어 약관 8종은 현재 main의 영어·일본어 버전 계약을 번역했다. 서비스 이름과 사업자 이름, 처리업체, 숫자, 권리와 의무는 원본을 보존한다. 사업자 주소와 통신판매업 번호는 기존 운영 화면의 공개 사업자 정보에서 확인한 값을 사용했다.

콘텐츠 언어와 음성 언어는 UI 언어와 별개다. 캐릭터 콘텐츠·Voice가 준비됐다고 가정하거나 다른 언어 음성으로 대체하지 않는다. 별도 작업 트리에서 진행 중인 이용약관 v4·결제약관 v3 개정은 main의 기존 v3·v2와 다르므로 해당 개정 병합 때 힌디어의 버전·동의 버전·시행일도 맞춘다.

## Required Follow-up

- 콘텐츠·음성의 힌디어 제공까지 확장할지 사용자 복귀 후 확인한다.
- 운영 약관 개정 병합 때 힌디어 버전과 시행일을 같은 변경으로 맞춘다.
- API migration과 힌디어 약관 seed load 후 클라이언트를 배포한다.
