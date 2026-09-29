---
schema_version: "llmwiki-1.0"
id: "RAW-LOCAL-GENERATION-REMOVAL-20260929-001"
type: "raw"
title: "Removal of the unreachable local chat generation path"
description: "The local persona, planner, prompt and LLM completion path in send_message was unreachable after chat generation moved to chat-svc; the user approved removing it together with its settings"
status: "archived"
source_layer: "raw"
event_type: "decision"
sensitivity: "normal"
synthesis_status: "ingested"
owners:
  - "TBD"
tags:
  - "chat"
  - "chat-svc"
  - "cleanup"
related_docs:
  - "../contracts/CONTRACT-0001-conversation-send-message.md"
  - "../decisions/ADR-0008-character-chat-port.md"
  - "../decisions/ADR-0009-reply-bubble-segmentation.md"
  - "../decisions/ADR-0020-conversation-progression-ownership.md"
verification: "corroborated"
created_at: "2026-09-29"
updated_at: "2026-09-29"
ingested_into:
  - "../contracts/CONTRACT-0001-conversation-send-message.md"
  - "../decisions/ADR-0008-character-chat-port.md"
  - "../decisions/ADR-0009-reply-bubble-segmentation.md"
---
# Removal of the unreachable local chat generation path

이 문서는 2026-09-29 하드코딩 설정값 전수조사 중에 확인한 사실과, 그에 따른 사용자 결정의 원문 근거다.

## Raw Input

조사에서 채팅 LLM 타임아웃(60초)만 설정이 없다는 점이 나왔다. 설정을 더하기 전에 그 경로가 쓰이는지 확인했고, 쓰이지 않았다.

- `send_message` 는 `is_delegated = True` 를 조건 없이 두고 있었다. 그래서 플래너 호출, 페르소나 렌더링, 프롬프트 조립, 재생 계획, 로컬 LLM 완성은 도달할 수 없는 코드였다.
- 코드 주석은 그 배선을 걷는 일을 "ADR-0017 이행 4단계"로 미뤄 두고 있었다. `llmwiki/` 에 ADR-0017 이라는 파일은 없다. 유지보수 기록을 보면 그 번호로 부르던 결정은 지금의 ADR-0020 이다.
- 프롬프트 창은 매 턴 만들어지고 버려졌다. 그 재료인 최근 80턴 조회도 매 턴 돌았다.
- 생성 시간 계측은 chat-svc 호출이 끝난 **뒤에** 시계를 시작해서 기록된 값이 늘 0 에 가까웠다.

사용자는 "이번에 전부 제거"를 골랐고, 범위는 "도달 불가 코드와 그 설정만"으로 정했다. 통화 클립 선택이 쓰는 LLM 클라이언트와 제공자별 키·모델 설정은 남긴다.

## Agent Notes

- `event_type` 은 decision 이다. 합성 대상은 CONTRACT-0001, ADR-0008, ADR-0009 다.
- 이 서비스의 OpenAI 음성 합성은 살아 있다. 음성 회선 없이 `POST /conversations/{ref}/messages` 로 온 턴에서 chat-svc 가 준 대사를 읽는다. 지우지 않았다.
- 사진 선택에는 예전에 플래너의 기본 계획(`emotion="neutral"`, `situation_tags=("general",)`)이 넘어갔다. 지금은 신호 없이 부른다. 두 경우 모두 무드는 good 이라 고르는 사진은 달라지지 않는다.
- `chat.turn` 기록의 `path`, `model`, `followup` 은 값이 하나로 굳었지만 자리를 남겼다. 읽는 쪽이 있는지 확인하지 못했다.
- 요청의 `stage` 는 받기만 하고 쓰지 않는다. 계약에 있는 필드라 스키마에 남겼다.
- `CHAT_LLM_PROVIDER`, `PLANNER_ENABLED`, `PLANNER_LLM_PROVIDER` 는 남아 있다. 약관의 AI 처리업체 고지가 이 값으로 업체를 고르기 때문이다. 고지의 근거를 옮기는 작업에서 지운다.

## Required Follow-up

- 약관 AI 처리업체 고지의 근거를 실제로 호출하는 업체 목록으로 옮기고 위 세 설정을 지운다. 같은 날 끝냈다(ADR-0027).
- `chat.turn` 기록을 읽는 대시보드나 질의가 있는지 확인한 뒤, 값이 굳은 필드를 정리할지 정한다.
