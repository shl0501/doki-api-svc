---
schema_version: "llmwiki-1.0"
id: "ADR-0009"
type: "decision"
title: "Reply Bubble Segmentation — Server-Side Paragraph Split, replies[] Contract"
description: "Split LLM replies on 2+ consecutive newlines into per-segment chatting_history rows and return a replies[] array, so history stays consistent and the rule is reusable for streaming"
status: "superseded"
superseded_by: "ADR-0020-conversation-progression-ownership.md"
owners:
  - "johnhuh619"
tags:
  - "chat"
  - "contract"
  - "ux"
applies_to:
  - "app/services/character_chat/service.py"
  - "app/api/schemas/conversation.py"
source_refs:
  - kind: "human"
    ref: "버블 분절 제안·결정 대화 (2026-07-15) — 분절 기준·계약 교체·순차 표시 확정"
  - kind: "raw"
    path: "llmwiki/raw/2026-07-15-chat-v1-1-bubble-split-task-1.md"
  - kind: "raw"
    path: "llmwiki/raw/2026-09-29-local-generation-removal.md"
  - kind: "test"
    path: "tests/services/character_chat/test_send_message.py"
related_docs:
  - "ADR-0008-character-chat-port.md"
  - "../contracts/CONTRACT-0001-conversation-send-message.md"
verification: "corroborated"
created_at: "2026-07-15"
updated_at: "2026-09-29"
review_after: "2027-01-15"
---
# Superseded

문단을 나누는 일은 이제 chat-svc 가 한다. 이 서비스는 chat-svc 가 준 세그먼트를 다시 나누지 않고 그대로 저장한다. 서버 쪽 분절기(`segmentation.py`)는 2026-09-29 에 지웠다([제거 기록](../raw/2026-09-29-local-generation-removal.md)).

이 문서의 결정 가운데 **계약은 그대로다.** 세그먼트마다 `chatting_history` 한 행을 남기고 `replies[]` 배열로 돌려준다. 계약의 기준은 [CONTRACT-0001](../contracts/CONTRACT-0001-conversation-send-message.md)이다.

# Context

LLM이 자연 생성하는 응답은 문단(빈 줄)로 나뉘는 경우가 많다. 이를 한 덩어리 버블로 보여주면
메신저 감성이 죽고, 캐릭터가 연달아 말을 보내는 리듬이 사라진다.

# Problem

분절을 어디서(서버 vs 클라이언트) 수행하고, 저장·API 계약을 어떻게 정의하며, 향후
스트리밍 전환과 어떻게 호환시킬지 정한다.

# Decision Constraints

- 라이브 채팅과 이력 조회(`GET /conversations/{id}/messages`)가 같은 버블 구조를 보여야 한다.
- iOS 클라이언트가 같은 계약을 재사용한다(클라이언트 중립).
- 스트리밍(SSE) 전환 시 계약·저장 모델이 깨지면 안 된다.

# Decision

1. **서버 분절** — `split_reply()`(순수 함수)가 연속 개행 2개 이상(`\n{2,}`)에서 분리하고,
   세그먼트를 strip, 빈 세그먼트 제거, 전부 비면 원문 strip 1개로 fallback한다.
   단일 개행은 버블 내 줄바꿈으로 유지한다.
2. **세그먼트당 `chatting_history` 행 저장** — user 1행 + character N행, 단일 트랜잭션,
   `last_chatting_id`는 마지막 세그먼트. 이력 GET이 자동으로 분절 구조를 반환한다.
3. **계약 교체** — 톱레벨 `reply`/`message_id`를 제거하고
   `replies: [{message_id, reply}]` 배열로 반환한다(배포 전이므로 병행 기간 없음).
4. **표시 리듬은 클라이언트 몫** — 안드로이드는 첫 세그먼트 즉시 + 이후 400ms 간격 순차 append.
5. **스트리밍 예약** — 같은 분절 규칙을 증분 적용(\n\n 경계에서 세그먼트 flush)하면 계약·저장
   모델 변경 없이 SSE로 전환 가능하다. 스트리밍에서의 영속화 invariant(세그먼트 단위 재정의)는
   해당 단계 스펙에서 결정한다.

# Why Selected

- 클라이언트 분절은 라이브/이력 불일치와 클라이언트별 규칙 중복(iOS)을 낳는다 — 서버 분절이
  정합을 공짜로 얻는다.
- 세그먼트가 개별 행이라 다음 턴 컨텍스트에 연속 assistant 발화로 들어가, 모델이 자기 분절
  스타일을 모방하는 부수 효과가 있다(의도됨).

# Alternatives Considered

- **클라이언트 표시 분절(저장은 단일 행)**: 이력 조회와 불일치, iOS 중복 — 기각.
- **단일 행 저장 + 조회 시 분절**: 분절 로직이 조회 경로마다 중복 — 기각.
- **세그먼트 그룹 id 컬럼 추가**: 재생성/피드백 기능 전에는 불필요, 마이그레이션 금지 제약 —
  보류(필요 시 재검토).

# Evidence

- 분절 규칙 단위 테스트 6종, 서비스/라우트 테스트 갱신 — 전체 119 passed.
- E2E: 백엔드 `segments=3` 로그와 앱 3버블 렌더링 일치, 안드로이드 가상시간 테스트로
  400ms 순차 표시 검증.

# Downsides / Debt

- 세그먼트당 flush로 id를 확보한다 — N+1 flush는 루프 후 단일 flush로 최적화 여지(경미).
- CRLF(`\r\n\r\n`) 응답은 분절되지 않는다 — OpenAI 호환 API는 LF 관례라 이론적 위험으로 수용.
- 영상통화 화면은 세그먼트를 joinToString으로 합쳐 단일 표시(분절 UX는 채팅방 한정) — 필요 시 확장.

# Reconsideration Conditions

- 스트리밍 전환 착수 시 이 결정의 5항을 스펙으로 구체화한다.
- 재생성/메시지 피드백 기능이 생기면 세그먼트 그룹핑(생성 단위 식별) 재검토.
