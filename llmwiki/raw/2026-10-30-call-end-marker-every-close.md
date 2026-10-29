---
schema_version: "llmwiki-1.0"
id: "RAW-CALL-END-MARKER-EVERY-CLOSE-20261030-001"
type: "raw"
title: "Call End Marker on Every Close"
description: "User decision that the call_end marker means the call ended, so every path that ends a call goes through one close function and leaves one marker"
status: "archived"
source_layer: "raw"
event_type: "decision"
sensitivity: "normal"
synthesis_status: "ingested"
owners:
  - "TBD"
tags:
  - "llmwiki"
  - "raw"
  - "call"
  - "lifecycle"
related_docs:
  - "../decisions/ADR-0020-conversation-progression-ownership.md"
  - "../decisions/ADR-0003-erd-v2-restructure.md"
verification: "corroborated"
created_at: "2026-10-30"
updated_at: "2026-10-30"
ingested_into:
  - "../decisions/ADR-0020-conversation-progression-ownership.md"
  - "../decisions/ADR-0003-erd-v2-restructure.md"
---
# Call End Marker on Every Close

이 문서는 2026-10-29~30 사용자 결정의 원문 근거다.

## Raw Input

사용자: 통화를 끝내는 함수를 하나로 모은다(api-svc 구조 점검 F22 ⑤, 99-종합 §7-1).

질문: `call_end` 마커의 뜻을 「통화가 끝났다」로 할지, 「사용자가 끝냈다」로 할지.
결정: 「통화가 끝났다」. 통화를 끝내는 일곱 길 모두 같은 함수를 지나 마커를 하나 남긴다.

## Agent Notes

- 일곱 길: 사용자 종료 정산 마감, 세션 거절, run 소실, 재진입 때 지난 판 접기(FREE_CHAT·게이트), 포기, 대화 기능이 꺼진 캐릭터 종료. 그전에는 앞의 둘과 마지막 하나만 마커를 남겼다. 나머지는 2026-09-09·09-23 에 길이 늘면서 상태만 바꾸는 코드로 들어와 마커가 빠졌다.
- 2026-09-07 `8979835` 의 테스트는 재진입 접기에 마커가 0개라고 고정했고, ADR-0020 「사용자 종료 요청 전에는 통화를 닫거나 `call_end` 마커를 만들지 않는다」를 근거로 삼았다. 이 결정으로 그 문장을 「자동 정산은 통화를 닫지 않는다, 닫는 곳은 하나이고 그때 마커를 남긴다」로 바꾼다.
- 방이 없으면 통화만 닫고 마커는 건너뛴다(전에는 사용자 종료 길이 `ValueError` 를 냈다). 닫힌 시각의 시계는 길마다 지금 쓰던 것을 그대로 둔다 — 요청 경로는 앱 시계, 워커는 DB 시계다. 재진입 때 지난 판의 종료 시각만 DB 시계로 바꾸면 같은 요청이 앱 시계로 찍는 새 판 시작보다 늦어져 이력 순서가 뒤집힐 수 있어서, 시계 통일은 따로 한다.
- 이미 끝난 통화에 다시 닫기를 불러도 마커는 하나다. 먼저 남은 마커의 시각을 유지한다.
- 이미 마커 없이 끝난 과거 통화를 되채우지는 않는다.
- 함께 정한 것: 목록에서 지운 방(`/conversations/{character_id}/leave`, `hidden_at`)은 회원이나 캐릭터가 새로 남긴 행(`sender_type` user·character)이 있어야 다시 보인다. 방 숨기기는 통화와 독립이라 통화 마커(`call_start`·`call_end`·`call_leave`)로는 되살리지 않는다. 마커가 모든 길에 남게 되면서, 워커의 run 소실 정리나 포기처럼 회원이 하지 않은 일로 지운 방이 다시 뜨는 것을 막는다.
- 반영: [ADR-0020](../decisions/ADR-0020-conversation-progression-ownership.md) 「Public Completion Contract」 절, [ADR-0003](../decisions/ADR-0003-erd-v2-restructure.md) 채팅·통화 통합 로그 항목.
