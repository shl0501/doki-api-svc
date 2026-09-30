---
schema_version: "llmwiki-1.0"
id: "RAW-MORNING-CALL-20260927-001"
type: "raw"
title: "Morning Call Backend Implementation"
description: "User authorization for recurring schedules, PostgreSQL outbox delivery workers, and morning call acceptance"
status: "archived"
source_layer: "raw"
event_type: "intent"
sensitivity: "normal"
synthesis_status: "ingested"
owners:
  - "TBD"
tags:
  - "morning-call"
  - "raw"
related_docs:
  - "../domains/morning-call.md"
verification: "corroborated"
created_at: "2026-09-27"
updated_at: "2026-09-27"
ingested_into:
  - "../domains/morning-call.md"
---
# Morning Call Backend Implementation

## Raw Input

사용자가 기존 모닝콜의 실제 구현을 요청하고 사용자 지정 시간, 큐, 스케줄러의 백엔드 구성을
물었다. 현지 시간·시간대·요일과 UTC 다음 실행을 DB에 저장하고 전용 스케줄러가 회차와
Outbox를 원자적으로 생성하며, 발송 워커가 만료 기한 내 재시도하는 안을 제시했다.
사용자는 “진행해봐”로 구현을 승인했다.

## Agent Notes

기존 로컬 화면·예약 저장과 FCM 발송 코드를 확인했다. 초기 안은 기존 PostgreSQL Outbox를
활용하고 결제 소비자와 별도 이벤트·프로세스를 사용한다. 기존 통화 이어하기 규칙을 유지하며
수락과 통화 ID 연결을 함께 커밋한다. 플랫폼 전화 UI와 클라이언트 서버 예약 전환은 별도다.
기본 120초 만료, DST gap 건너뛰기·fold 첫 시각, 저장된 시간대 유지, 미등록 기기의 회차
건너뛰기는 구현을 구체화한 초기 정책이며 독립적인 사용자 선택으로 확정된 것은 아니다.

## Required Follow-up

- 운영 배포 전 집중 예약 부하와 FCM 실제 수신을 확인한다.
- 클라이언트가 서버 예약 API, 수신 확인, 중복 억제, 수락·거절을 연결하고 기존 로컬 알림을 정리한다.
