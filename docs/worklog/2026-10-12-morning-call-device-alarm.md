# 모닝콜: 기기 알람으로 울리는 iOS 기기에는 푸시를 소리 없이 + 일정 변경 동기화 푸시

## 무엇을 바꿨나

iOS 가 AlarmKit 알람을 건 예약은 그 기기에만 회차 푸시를 소리 없이 보내고, 일정이 바뀌면 그런
기기에 조용한 동기화 푸시를 보낸다. 브랜치 `feat/morning-call-device-alarm` 의 기능 커밋을 본다
(커밋 해시는 PR 에서 확인). 짝 PR: frontend #121.

- 마이그레이션 `136_device_morning_call_alarms`: `member_device.morning_call_alarms` (JSONB, NULL 허용)
- API `PUT /api/v1/me/morning-call-alarms` `{token, alarms: [{character_id, revision}] | null}`
- 발송기: 표시·버전이 맞는 기기만 APNs `sound` 제거 + `interruption-level: passive` + data `device_alarm: "1"`
- 일정 저장·해지 → 표시가 있는 기기마다 outbox `morning_call.alarm_sync` → background 푸시
  (`content-available: 1`, `apns-priority: 5`, data `type: "morning_call_sync"`, 15분 TTL)

## 왜

- 앱이 꺼져 있으면 AlarmKit 알람과 서버 푸시 소리(`default`)가 같은 시각에 함께 울렸다.
  Notification Service Extension 은 새 타깃·App Group·프로비저닝이 필요해 서버에서 해결했다.
- 표시를 **기기 단위**로 둔 이유: 같은 회원의 Android·알람 권한 거부 iOS 는 지금처럼 소리 푸시를 받아야 한다.
- **예약별·버전별**로 둔 이유: 앱은 서버 시간대 ≠ 기기 시간대면 알람을 걸지 않는다. 기기 단위
  on/off 만 두면 그 예약은 알람도 소리 푸시도 없이 지나간다. 버전이 다르면(다른 기기에서 일정을
  바꿨는데 이 기기가 아직 모르면) 기기 알람은 옛 시각에 걸려 있으므로 소리 푸시를 보낸다.
  판단이 어긋날 때 늘 **소리를 내는 쪽**으로 기운다.
- 동기화 푸시는 API 프로세스가 아니라 기존 모닝콜 발송 워커(outbox)로 보낸다. FCM 자격증명이
  확실히 있는 곳이 워커이고, 일정 저장과 같은 트랜잭션에 넣어 저장이 취소되면 함께 사라진다.

## 지금 진행 중인 것

- frontend #121 에 앱 쪽(보고·background 처리·`UIBackgroundModes`)이 함께 들어가 있다. 두 PR 은
  **서버 먼저** 배포해도 안전하다(앱이 보고하지 않으면 NULL → 예전 동작). 앱만 먼저 나가면 보고
  API 가 404 라 표시가 안 잡히고 예전처럼 소리가 겹친다(위험 없음).
- 실기기 확인 전이다. 실제 푸시는 보내지 않았다.

## 다음 세션이 알아야 할 것

- **마이그레이션 번호**: 136 을 썼다. 다른 세션(프로필 썸네일)이 136 을 먼저 머지하면 이 파일을
  137 로 바꾸고 `down_revision` 과 `tests/migrations/test_clean_rollout_chain.py` 를 고친다.
- **되돌리기**: 앱이 계속 보고해도 서버 코드만 되돌리면 소리 푸시로 돌아간다. 컬럼까지 내리려면
  `alembic downgrade 135_hide_retired_on_web`. 큐에 남은 `morning_call.alarm_sync` 작업은 옛 워커가
  집지 않으므로(`claim_due` 가 타입으로 거른다) `DEAD` 로 정리하면 된다.
- **JSONB NULL**: 컬럼은 `JSON(none_as_null=True)` 이다. 이게 없으면 Python `None` 이 JSON `null`
  로 저장돼 `IS NOT NULL` 필터(동기화 대상)가 깨진다. Postgres 통합 테스트가 이걸 지킨다.
- `scheduler.token_hash` 는 `device_alarms.token_hash` 로 옮기고 재수출만 한다(기존 import 경로 유지).
- 동기화 작업은 더 새 버전이 생기면 `SUPERSEDED` 로 버린다. 죽은 토큰 정리는 회차 푸시만 한다.
- 남은 위험: 이 기기 시간대가 알람을 건 뒤에 바뀌면(여행) 서버는 여전히 소리 없이 보내고, 알람은
  새 현지 시각에 울린다. 앱을 열면 다시 맞춘다. 사용자가 시스템 설정에서 알람 권한을 끄면 다음
  앱 실행 때 `alarms: null` 을 보낼 때까지 소리 없는 푸시가 간다.
