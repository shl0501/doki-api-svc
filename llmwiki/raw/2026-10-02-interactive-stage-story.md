---
schema_version: "llmwiki-1.0"
id: "RAW-STAGE-STORY-20261002-001"
type: "raw"
title: "Approved Existing Stories and Occupational Roleplay"
description: "Approval to implement the existing stage preludes and revise new characters around workplace encounters and explicit player roles"
status: "archived"
source_layer: "raw"
event_type: "intent"
sensitivity: "normal"
synthesis_status: "ingested"
owners:
  - "TBD"
tags:
  - "character"
  - "stage"
  - "story"
related_docs:
  - "../decisions/ADR-0028-interactive-stage-story.md"
verification: "corroborated"
created_at: "2026-10-02"
updated_at: "2026-10-02"
ingested_into:
  - "../decisions/ADR-0028-interactive-stage-story.md"
---
# Approved Existing Stories and Occupational Roleplay

## Raw Input

사용자는 기존 캐릭터의 스토리를 승인하고 DB 구조 변경과 화면 제작을 요청했다. 새 다섯 캐릭터는 직업을 가진 사람과 평범하게 만나는 이야기가 아니라 직업 현장에서 시작되는 롤플레잉이어야 한다고 수정했다. 예시는 간호사와 병원에서, BJ와 팬미팅에서 만나 애프터를 잡고, 아이돌과 공연 스태프로 무대 뒤에서 만나는 것이다. 사용자에게도 직업·상황·역할을 부여한다.

기존 요청은 기존 일곱 명과 새 다섯 명의 프로필·TMI·세 단계, 단계당 사진 두세 장의 기획이다. 필요한 새 사진은 타이밍과 내용만 기록한다. 기술적으로 영상 대화여도 같은 장소에서 실제 만나는 컨셉을 유지한다.

## Agent Notes

승인된 실제 사진 시안은 기존 다섯 캐릭터의 열다섯 단계다. 유이·정다은 여섯 단계와 새 다섯 명 열다섯 단계는 제작 기획으로 보존하며 이번 DB 반영 대상에 넣지 않는다. 기존 단계 ID·UUID·목표·진행·정산을 바꾸지 않는 패널 확장을 선택했다. 운영 적용을 수행한 기록은 아니다.

## Required Follow-up

화면·스키마·검증·적용 순서를 ADR-0028에 합성했다. 운영 반영은 지원 클라이언트 배포와 콘텐츠 백업 후 별도 적용 절차를 따른다. 새 캐릭터는 역할을 명시한 기획서에서 검토한다.

## Follow-up: Opening Flow Regression

사용자는 실제 스테이지 미리보기에서 승인 시안과 달리 최초 도입 화면이 사라졌다고 지적하고 전체 흐름을 보여달라고 요청했다. 구현 때 표지와 두 장의 도입 독백을 스크롤 피드로 합친 것이 원인이었다. 표지 → 별도 도입 2장 → 대화·선택·사진 → 장소 도착 → 실제 만남 진입 순서로 복원한다. 미리보기 마지막에는 실제 통화 요청 없이 기획된 첫 인사 연출을 보여준다.
