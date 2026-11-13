---
schema_version: "llmwiki-1.0"
id: "ADR-0024"
type: "decision"
title: "Resumable Video Call Until Finalize or Abandon"
description: "An unfinished call stays active across exits; re-entry returns the same call_id and chat-svc run, exposes the transcript, and can still finalize"
status: "draft"
owners:
  - "TBD"
tags:
  - "call"
  - "chat-svc"
  - "resume"
applies_to:
  - "app/services/conversation/service.py"
  - "app/api/routes/conversations.py"
  - "app/api/routes/conversation_stream.py"
  - "app/services/character/chat_svc.py"
source_refs:
  - kind: "raw"
    path: "llmwiki/raw/2026-11-13-admin-normal-calls.md"
  - kind: "raw"
    path: "llmwiki/raw/2026-09-22-resumable-call.md"
related_docs:
  - "ADR-0020-conversation-progression-ownership.md"
  - "../raw/2026-09-22-resumable-call.md"
verification: "corroborated"
created_at: "2026-09-22"
updated_at: "2026-11-13"
---
# Context

2026-08-31 통합 브랜치 재구성은 통화 이어하기를 최종 트리에서 제외하고 재진입을 새 도전으로 정했다. 2026-09-07 durable finalization 도 이어하기를 범위 밖으로 뒀다. 사용자는 이 제품 결정을 뒤집어, finalize 되지 않은 통화는 조회·이전 대화 보존·재진입·finalize 가 모두 가능해야 한다고 결정했다. 설계 정본은 `docs/superpowers/specs/2026-09-22-resumable-call-design.md` 다.

# Decision

- 같은 회원·캐릭터의 `active` 통화가 있고 그 run 이 살아 있으면(chat-svc `ACTIVE`·턴 소진·`RESOLVING`, 또는 우리 원장에서 자동 정산 완료인데 `/end` 를 안 누른 판) `POST /conversations/{id}/calls` 는 같은 `call_id` 를 돌려주고, run 에 사용자 발화가 있으면 `resumed: true` 를 싣는다. run 이 terminal(COMPLETED/ABANDONED, 404)이거나 우리 원장에 정리 대기가 고정돼 있을 때만 지난 통화를 접고 새 통화를 연다. chat-svc 조회 실패는 '모른다'이며 새 통화를 열 근거가 아니다 — 그때 `resumed` 는 우리 DB 의 이 통화 동안 사용자 발화 기록으로 가른다.
- 판정은 우리 원장(정산 완료·정리 대기)이 먼저이고, 모를 때만 `chat_svc.run_liveness`(스냅샷 한 번, `RUN_NOT_FOUND` 404 만 terminal, 깨진 본문은 unknown) 로 한다. 원격 조회 동안 pair lock 트랜잭션을 잡지 않고, 돌아와서 통화·intent·run 을 다시 읽는다(그 사이 접수된 `/end` 는 409).
- `POST /calls/{id}/leave`(204, 멱등) 는 통화 화면 이탈이다. 통화·run 은 그대로 두고 `call_leave` system 마커만 남긴다. `POST /calls/{id}/abandon` 은 명시적 포기로 유지한다.
- `GET /calls/{id}` 는 통화 필드 + `session{run_status, turns_used, turns_remaining, turn_limit, messages[], affinity}` 를 돌려준다. 전사는 chat-svc run 에서 읽고 복사본을 만들지 않는다. run 이 없거나 못 읽으면 `session: null`. 끝난 통화도 조회된다.
- `session.affinity{score, target, last_turn_no, last_turn_total, top_category}` 는 chat-svc 스냅샷의 `affinity` 블록을 투영한다(2026-10-15). 재진입 화면이 게이지를 다음 평가 전까지 0 으로 그리던 문제를 막는다. 공략도 없는 판·블록이 없거나 어긋난 판은 `null` 이고 나머지 필드는 그대로다.
- `GET /conversations` 의 각 행에 `active_call{call_id, mission_stage, started_at}` 을 싣는다(chat-svc 왕복 없음).
- `POST /conversations/{ref}/opening:stream` 은 run 에 사용자 턴이 있으면 `409 OPENING_ALREADY_PLAYED` 다.
- `mission_stage`·게스트 통화 횟수·정상 정산 계약은 유지한다. 게스트 한도는 새 통화 생성에만 적용해 마지막 허용 통화도 이어갈 수 있다. 이어하기에 기한은 없다. DB 마이그레이션 없음 — `video_chatting.chat_svc_run_id` 류 스냅숏 컬럼은 여전히 금지한다(`tests/test_resumable_call_contract.py`).
- 통화에 묶인 run 이 있으면 발화 경로는 다른 run 을 열지 않는다. chat-svc 를 못 읽으면(unknown) 묶인 run 을 그대로 쓰고, 턴 소진은 `409 CALL_RUN_EXHAUSTED`, 닫힌 run 은 `409 CALL_RUN_CLOSED` 다. `bind_call_run` 은 옛 run 이 확실히 terminal 일 때만 재바인딩한다.
- 워커는 chat-svc의 `404`와 `detail.error.code=RUN_NOT_FOUND`가 일치할 때만 소실로 센다. 연속 3회·120초 이상이면 작업을 `RUN_GONE`으로 은퇴시키고 통화를 `ended`로 닫는다. run·통화·전사·intent 행과 접수된 `end_requested_at`은 보존하고, `completed_at`·PASS/FAIL·관계 단계는 만들거나 바꾸지 않는다. 대기 중이거나 재요청한 `/end`에는 `409 CALL_RUN_CLOSED`를 반환하고 새 통화를 허용한다. 관찰 도중 run이 읽히거나 다른 오류가 발생하면 연속 횟수를 초기화한다. 관찰은 DB 시각·현재 원장 행·lease 검증을 따르며 성공적으로 커밋된 은퇴만 error 로그를 남긴다.

# Consequences

- chat-svc 의 "접속은 늘 새 run" 세션 규칙은 그대로다. api-svc 가 열린 통화 동안 intent 에 묶인 run 을 재사용하므로 새 세션이 열리지 않는다.
- 클라이언트가 이탈 시 `/leave` 를 부르고 `resumed` 를 읽기 전까지는 사용자 동작이 바뀌지 않는다(안전한 선배포).
- ADR-0020 §3 의 "`resume_or_create_session` 이 자기 원장으로 재입장을 막는다" 서술은 chat-svc 쪽 논의이며 이 결정과 무관하다.

## Amendment 2026-11-13 — Admin Normal Calls

인증된 활성 회원 중 지정 관리자 계정은 캐릭터의 `FREE_CHAT`·무제한 턴 챕터를 바로 연다. 캐릭터 ID 목록을 두지 않으므로 신규 등록 캐릭터에도 적용된다. 일반 회원의 미션 진입 및 관계 진행은 유지한다. 별도 시연의 서지안·일론은 이 API 통화 경로를 사용하지 않으며 이번 변경 대상이 아니다.

- 일반 챕터를 `video_chatting.character_stage_id`에 시작 시 고정하고 실제 chat-svc 세션도 그 챕터로 연다. 관계 원장·문자 채팅의 챕터 선택·콘텐츠 잠금은 바꾸지 않는다.
- 관리자에게 과거 미션 판이 있으면 기존 `abandon_call`로 접고 정확한 run의 정리가 끝난 후 일반 통화를 연다. 정리 중에는 기존 재시도 오류를 유지하며 미션 성공을 만들어 내지 않는다. 이미 일반 통화인 판의 이어하기는 유지한다.
- 도전 요금은 받지 않고 일반 통화의 기존 분 과금·이용권 규칙을 따른다. 챕터가 없으면 `409 NORMAL_CALL_NOT_READY`이며 미션으로 대체하지 않는다. 기존 통화 활성화·언어/음성 준비 검사는 유지한다.
- 검증 근거: `tests/services/test_admin_normal_calls.py`의 관리자·일반/게스트 분리, 신규 ID, 관계 비변경, 과거 미션 정리, 챕터 미비, 분 과금 사례.
