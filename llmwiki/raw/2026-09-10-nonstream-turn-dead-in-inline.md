---
schema_version: "llmwiki-1.0"
id: "RAW-NONSTREAM-TURN-20260910-001"
type: "raw"
title: "Non-streaming turn path is dead under inline generation"
description: "GENERATION_EXECUTION_MODE=inline 배포에서 비스트림 턴 경로가 502 로 죽어 있다"
status: "archived"
source_layer: "raw"
event_type: "conflict"
sensitivity: "normal"
synthesis_status: "pending"
owners:
  - "johnhuh619"
tags:
  - "llmwiki"
  - "raw"
  - "chat"
  - "conflict"
related_docs: []
verification: "corroborated"
created_at: "2026-09-10"
updated_at: "2026-09-10"
ingested_into: []
---
# Non-streaming turn path is dead under inline generation

이 문서는 아직 wiki 에 합성되지 않은 원문 근거다.

## Raw Input

로컬에서 통화가 안 된다는 신고를 쫓다가 나온 것이다. **앱은 정상이다** — 앱은 스트림
경로를 쓴다. 죽어 있는 것은 비스트림 경로다.

```
POST /api/v1/conversations/{id}/messages:stream   →  대사가 나온다   ✓
POST /api/v1/conversations/{id}/messages          →  502            ✗
```

사슬은 이렇다.

```
api-svc  chat_svc.send_turn (chat_svc.py:803)
         → POST /v1/runs/{id}/messages        (202 접수)
         → GET  /v1/runs/{id}  폴링하며 대사가 늘기를 기다림

chat-svc adapters/http/app.py
         POST /messages         → _accept_message → job 을 적기만 한다.
                                  실행 모드 분기가 **없다**
         POST /messages:stream  → app.py:856 에서 INLINE 분기 → 그 자리에서 생성

generation_jobs.execution_mode 는 들어온 경로를 그대로 적는다
         turn_intake.py     → "worker"
         inline_generation  → "inline"
```

`GENERATION_EXECUTION_MODE=inline` 배포에는 generation 워커가 없다
(`chat-svc/deploy/roles.yaml`: "generation 역할은 없다 — API가 inline으로 직접
수행한다"). 그래서 `/messages` 로 들어온 `worker` job 은 **꺼내 갈 주체가 없다.**
실행파일 `relationship-quest-generation-worker` 는 pyproject 에 있지만 어느 역할도
그것을 띄우지 않는다.

api-svc 는 그 job 이 끝나기를 60초 폴링하다 `chat_svc.turn_timeout` 을 찍고
`CHAT_DELEGATION_UNAVAILABLE` (502) 로 떨어진다.

## Evidence

로컬 `runtime.generation_jobs` 집계.

```
execution_mode | status  | count |   처음     |  마지막
---------------+---------+-------+------------+-----------
inline         | READY   |   263 | 2026-09-03 | 2026-09-10   ← 앱(스트림)
inline         | FAILED  |     2 | 2026-09-03 | 2026-09-03
worker         | PENDING |     3 | 2026-09-10 | 2026-09-10   ← 비스트림. 전부 물림
```

`worker` 행은 전부 `lease_expires_at = NULL` 이다 — 한 번도 집어간 적이 없다는 뜻이다.
같은 시각 같은 컨테이너에서 스트림 경로는 정상으로 `READY` 를 만든다.

## Agent Notes

`event_type: conflict`. 두 레포 사이의 계약 불일치이고 어느 한쪽의 버그로 보기 어렵다.

**언제부터인가**: `send_turn` 이 `/messages` 를 쓴 것은 최소 2026-09-01(7a2d687)부터이고
그 전에도 같은 형태였다. chat-svc 의 inline 생성은 2026-08-29(b2a482c4)에 도입됐고,
로컬 compose 가 `inline` 으로 바뀐 것은 2026-09-03(deployments 95a62ea)이다.
**그 시점부터 이 경로는 계속 죽어 있었다.** 아무도 안 써서 드러나지 않았을 뿐이다.

조사 중 시각 상관(`01:54` 마지막 성공 → `01:58` 재기동 → `02:02` 실패)만 보고 최근
머지를 원인으로 잘못 지목했다. 실제로는 재기동 이후 **조사자가 비스트림 경로만
두드린 것**이었고, 그 전 성공 기록은 전부 앱이 만든 스트림 호출이었다. 시각 상관을
인과로 읽은 실수다.

## Required Follow-up

셋 중 하나를 골라야 한다. 설계 의도를 아는 쪽이 정한다.

1. **api-svc `send_turn` 을 `messages:stream` 으로 옮긴다** — 폴링을 걷고 SSE 를 소비한다.
   비스트림 클라이언트에게는 서버가 모아서 한 번에 돌려준다.
2. **chat-svc `/messages` 가 inline 에서도 생성하게 한다** — 접수 후 같은 프로세스에서
   생성을 돌리고 202 대신 결과를 기다리게 하거나, 배경 태스크로 실행한다.
3. **비스트림 경로를 명시적으로 닫는다** — inline 배포에서 501/410 을 내고 문서에 적는다.
   지금은 60초를 기다린 뒤 "일시적 오류"(retryable: true)라고 답해, 클라이언트가 영원히
   재시도하게 만든다. 셋 중 가장 작고, 적어도 거짓말은 멈춘다.

지금 앱은 스트림만 쓰므로 사용자 영향은 없다. 다만 **안드로이드나 다른 클라이언트가
비스트림을 쓰면 즉시 막힌다.**
