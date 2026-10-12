# 2026-10-12 모닝콜 30초 + 부재중 알림 (서버)

## 무엇을 바꿨나

- `MORNING_CALL_EXPIRY_SECONDS` 기본값 120 → 30. 울리기 시작해 30초 안에 안 받으면 회차가 만료된다.
- 만료된 회차는 회차 푸시가 접수(SENT)된 기기마다 부재중 푸시(`morning_call.missed` outbox)를 한 번 보낸다.
  - `app/services/morning_call/missed.py` — 예약(`enqueue_missed`)과 발송 직전 확인(`prepare_missed`)
  - `transport.FCMSender.send_missed` — 소리 없는 알림. Android data message, iOS alert + content-available,
    같은 `apns-collapse-id` 로 울리던 알림을 바꾼다
  - 결과 처리는 동기화 푸시(`finish_sync`)와 같다
- 짝: frontend PR #121 의 4차 커밋(e65eb8c) — 앱이 부재중을 받아 알림을 걷고 기기 알람을 멈춘다.

## 왜

- 사용자 요청: 전화처럼 30초만 울리고, 못 받으면 부재중으로 남긴다.
- 울린 적 없는 기기(발송 실패·토큰 없음)에는 "놓쳤다"고 알리지 않으려고 SENT 기기만 고른다.

## 지금 진행 중인 것

- dev/prod env 에 `MORNING_CALL_EXPIRY_SECONDS` 덮어쓰기는 없다(키 이름으로 확인). 기본값이 그대로 쓰인다.
- 앱 쪽은 frontend #121 이 머지·배포돼야 부재중 알림이 Android 에서 보인다. 그 전의 Android 앱은
  `morning_call_missed` data message 를 모르므로 무시한다(알림이 안 뜬다). iOS 구버전은 시스템이
  알림을 그대로 띄운다.

## 다음 세션이 알아야 할 것

- 되돌리기: env 에 `MORNING_CALL_EXPIRY_SECONDS=120` 을 넣고 재배포하면 울리는 시간만 돌아간다.
  부재중 발송을 끄는 스위치는 없다 — 끄려면 `scheduler.schedule_due` 의 `enqueue_missed` 호출을 뺀다.
- 30초 안에 FCM 재시도가 끝나야 한다. 사업자 지연(Retry-After)이 길면 회차 만료로 잘린다
  (`test_retry_limit_and_provider_delay_are_respected` 를 20초 지연으로 바꾼 이유).
- iOS 의 앱 안전망(`MorningCallAlarms.stopStale`)도 30초를 상수로 들고 있다. 서버 값을 바꾸면 같이 바꾼다.
