---
schema_version: "llmwiki-1.0"
id: "RAW-VOICE-RETIRE-GUARD-RACE-20260911-001"
type: "raw"
title: "Voice retire guard race between usage lookup and retire accepted as a known limitation"
description: "User decision (2026-09-11): the window between the backoffice api-svc usage lookup and the voice retire is not locked; it is accepted as a known limitation, and the lookup endpoint is merged into backoffice local main"
status: "archived"
source_layer: "raw"
event_type: "decision"
sensitivity: "normal"
synthesis_status: "ingested"
owners:
  - "TBD"
tags:
  - "character"
  - "voice-svc"
  - "backoffice"
  - "decision"
related_docs:
  - "../decisions/ADR-0018-character-voice-id-uuid.md"
  - "2026-09-11-voice-character-lookup-contract.md"
verification: "corroborated"
created_at: "2026-09-11"
updated_at: "2026-09-11"
ingested_into:
  - "../decisions/ADR-0018-character-voice-id-uuid.md"
---
# Voice retire guard race between usage lookup and retire accepted as a known limitation

이 문서는 2026-09-11 사용자가 내린 retire 가드 경합 처리 결정과 사용처 조회 경로 병합 사실의 원문 근거다. ADR-0018에 합성되었다.

## Raw Input

- 상황: 백오피스 voice-svc는 Voice를 retire하기 전에 backoffice api-svc `GET /api/v1/admin/voices/{voice_id}/characters`로 사용처를 묻는다. 매핑(api-svc DB)과 Voice 원장(백오피스 voice-svc DB)이 서로 다른 DB라 조회와 retire 사이에 잠금이 없다. 조회 직후 어드민에서 그 Voice를 캐릭터에 새로 지정하면 retire가 통과할 수 있다.
- 사용자 결정: 운영자가 같은 Voice를 동시에 다루는 일은 드물어 이 창을 알려진 한계로 감수한다. 추가 잠금 장치는 만들지 않는다.
- 사실: 사용처 조회 경로 구현은 backoffice 레포 로컬 `main`에 `c9dae1b`로 들어갔다(원격 푸시 전). backoffice api-svc 전체 테스트 144건이 통과했다.
- 사실: 호출자(retire 차단)는 백오피스 voice-svc Python 통합 작업에서 구현한다. 그 작업은 조회 200과 빈 `items`일 때만 retire를 진행하고, 나머지는 모두 막는다(fail-closed).

## Agent Notes

- `event_type: decision`. 앞선 raw(`2026-09-11-voice-character-lookup-contract.md`)의 Agent Notes·ADR-0018 Open Questions에 남아 있던 경합 질문을 해소한다.
- 합성 위치: ADR-0018 Accepted Downsides And Technical Debt에 경합 항목을 옮기고, Reconsider When에 재검토 조건(경합이 실제 문제를 일으킬 때)을 더했다. Decision의 구현 상태와 Evidence의 "미병합" 서술을 `c9dae1b` 기준으로 고쳤다.
- 경합이 생겼을 때의 영향은 "통화 음성이 실패할 수 있다"까지만 적었다. retire된 Voice로 발화 접수가 거절된 뒤 자막으로 떨어지는지는 코드로 확인하지 않았다.

## Required Follow-up

- 백오피스 voice-svc retire 가드(호출자) 구현이 병합되면 ADR-0018 Open Questions의 남은 항목을 닫는다.
- `POST /voices/validate` 존재 검증 도입 여부는 여전히 미정이다.
