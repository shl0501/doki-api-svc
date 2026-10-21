# 2026-10-21 열린 run 의 언어 전환 (chat-svc + api-svc)

## 무엇을 바꿨나

계정 언어를 바꾸고 하던 판(대화방·이어하기 영상통화)으로 돌아오면, 같은 run 을 잇되 다음 대사·음성부터 새 언어로 나온다.
- chat-svc `feat/run-locale-switch`: `POST /v1/runs/{id}/locale` 를 추가했다.
- api-svc `fix/run-locale-switch`: `_open_run` 재사용 경로와 `ensure_run_for_call` 이 이 엔드포인트를 부른다.
- 커밋 해시는 각 PR 을 본다.

## 왜

대표 신고: 힌디어로 대화하다 나가서 앱 언어를 한국어로 바꾸고 다시 들어오면(특히 통화) 힌디어로 나온다.
- 원인: run 이 생성 때 locale·voiceId 를 pin 하고, 열린 run 은 계속 재사용된다. 통화는 기한 없는 이어하기라 영영 옛 언어였다.
- 이전 설계(ADR-0023 "기존 run 은 유지")를 대표 결정으로 개정했다.
- run 을 닫고 새로 여는 안은 버렸다. 강제 정산은 턴이 남은 판을 판정해 부당한 FAIL 을 남기고, 포기는 진행 중이던 대화와 턴을 버린다.

## 동작

**chat-svc**
- 같은 release 안 같은 UID 의 다른 언어 사본으로 바꾼다. 바꾸는 것은 run_content_snapshots 의 세 version ID, chapter_runs.locale, voice_id 다.
- 턴·평가 커서·공략도·지난 대화·첫 대사(turn 0)는 그대로 둔다.
- 거절하는 경우:
  - 판정 계약이나 평가기 pin 이 다른 사본: `409 LOCALE_SWITCH_INCOMPATIBLE`. 2026-10-21 기준 이하은·서지안의 5개 챕터 사본이 이에 해당한다(assessor r6 ↔ r5).
  - 생성 중이거나 평가가 끝나지 않은 run: `409 RUN_LOCALE_SWITCH_BUSY`.

**api-svc**
- BUSY 면 최대 4초 동안 0.5초 간격으로 다시 묻는다.
- 그 밖의 거절, 그 언어 Voice 없음, 계정 언어 조회 실패는 모두 기존 언어로 잇고 `run_locale.kept` 경고 로그를 남긴다. 대화는 막지 않는다.
- 전환이 되면 그 run 에 묶인 통화의 `session_request.body` locale·voiceId 도 맞춘다. 통화는 턴마다 이 저장값과 계정 언어를 비교하므로, 평소 추가 비용은 계정 언어 DB 조회 하나다.

## 지금 진행 중인 것

- chat-svc 의 PostgreSQL 테스트(`tests/integration/journey/test_run_locale_switch_postgres.py`)는 로컬에 PG 가 없어 돌리지 못했다. CI 의 PG 레인에서 확인해야 한다.
- 받아쓰기(ASR) 언어는 이 작업 범위가 아니다. 다른 세션이 `services/streaming-gateway-asr-lang`(앱이 asr_start 에 언어를 싣는다)에서 진행 중이다.
  - 앱은 통화 시작 때의 언어가 아니라 지금 계정 언어를 실어야 한다.
  - frontend 는 아직 asr_start 에 언어를 싣지 않는다.

## 다음 세션이 알아야 할 것

- 배포 순서는 chat-svc 먼저, 그다음 api-svc 다. 반대로 하면 api-svc 가 404 를 받고 기존 언어로 잇는다(무해).
- migration 은 없다. 되돌리려면 api-svc 의 `align_run_locale` 호출 두 곳을 빼면 된다. 이미 전환된 run 은 그 언어로 남는다.
- 평가 입력 fingerprint(`assessment_fingerprint.py`)는 content version ID 를 해시한다.
  - 평가가 남은 턴이 있을 때 pin 을 바꾸면 그 턴의 fingerprint 가 달라져 충돌한다. 그래서 BUSY 로 막는다.
  - 이 조건을 풀지 말 것.
- 첫 대사(turn 0)는 생성 작업·TTS 이벤트와 함께 고정돼 있어 바꾸지 않는다. 첫 대사만 본 사용자는 첫 대사를 옛 언어로 보고, 다음 답부터 새 언어가 된다(대표 결정 (a)).
- chat-svc 의 열린 run 은 사용자×캐릭터당 하나라 대화방과 통화가 같은 run 을 쓸 수 있다. 어느 경로로 바꾸든 `_record_session_locale` 가 그 run 에 묶인 통화 기록을 맞춘다.
