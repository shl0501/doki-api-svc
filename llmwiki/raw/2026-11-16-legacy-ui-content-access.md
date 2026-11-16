---
schema_version: "llmwiki-1.0"
id: "RAW-LEGACY-UI-CONTENT-ACCESS-20261116-001"
type: "raw"
title: "Legacy UI and Content Access Rollback"
description: "User request to restore legacy Android UI and remove newcomer segmentation and content identity verification requirements"
status: "archived"
source_layer: "raw"
event_type: "intent"
sensitivity: "normal"
synthesis_status: "ingested"
owners:
  - "TBD"
tags:
  - "content"
  - "config"
  - "identity"
related_docs:
  - "../domains/content-access.md"
  - "../decisions/ADR-0026-app-settings-store.md"
verification: "corroborated"
created_at: "2026-11-16"
updated_at: "2026-11-16"
ingested_into:
  - "../domains/content-access.md"
  - "../decisions/ADR-0026-app-settings-store.md"
---
# Legacy UI and Content Access Rollback

## Raw Input

사용자는 신규 가입자 콘텐츠 제한 해제와 홈·쇼츠의 예전 화면 복귀를 선택하고 실행을 승인했다.
추가로 본인인증 없이 캐릭터와 콘텐츠를 볼 수 있도록 요청했다.

## Agent Notes

- 신규·기존 콘텐츠 분기만 지우며 관리자 미리보기·파일럿 전용 콘텐츠는 보존한다.
- 화면 전환의 테스터 예외도 비워 모든 안드로이드 회원에게 예전 화면을 준다.
- 콘텐츠 인증 요구는 별도 공개 정책으로 해제한다. 등급을 전체 이용가로 재분류하거나 회원을 인증 완료로 조작하지 않는다.
- 유료 구매·관계 단계·지역 제한과 이미 확인된 미성년 제한은 보존한다.
- 웹은 비로그인도 서버 접근 판정을 조회하며 쇼츠의 등급별 강제 제외를 없앤다.
- iOS 플랫폼 숨김은 본인인증과 별도여서 기존 정책을 유지하는 범위로 준비했다.

## Required Follow-up

- 서버와 웹을 함께 배포하고 비로그인·미인증 회원의 접근 및 구매 잠금 보존을 확인한다.

## Scope Correction

사용자는 처음 웹·안드로이드 적용과 iOS 숨김 유지로 답한 뒤, 곧바로 “안드로이드만 하면 돼”로
적용 범위를 좁혔다. 위 웹 변경 계획은 철회했다. 웹 변경은 원복하고, 서버 공통 설정은 보존하며
안드로이드 요청에만 콘텐츠 신규·기존 분기 해제와 본인인증 생략을 적용한다.
서버의 기존 배포는 마이그레이션·서비스 교체 전에 중단했다.
