# 2026-10-23 앱 안 피드백 보상

## 무엇을 바꿨나
스테이지 클리어 뒤 앱 안 피드백(별점·한 줄 의견)과 1회 무상 크레딧. api-svc #196(마이그레이션 151) +
frontend #207(Android·웹·iOS 통화 화면).

## 왜
대표가 "리뷰 남기면 보상"을 원했다. 스토어 별점·리뷰 보상은 Google Play·App Store 정책 위반이라
보상은 앱 안 피드백에만 주고, 4점 이상에게만 스토어 공식 리뷰 창을 보상과 무관하게 띄운다.
이 둘을 엮으면(예: "스토어 리뷰 쓰면 지급") 정책 위반이 된다 — 바꾸지 말 것.

## 지금 진행 중인 것
- 두 PR 리뷰·머지 대기. 배포 순서: api-svc 먼저(앱은 GET 실패 시 창을 안 띄워 순서가 틀려도 무해).
- Android 는 다음 Play 출시(1.0.43~)에, iOS 는 다음 TestFlight 에 들어간다.

## 다음 세션이 알아야 할 것
- 끄기: `promo.feedback.enabled=false`(묻지 않음), 보상만 끄기: `promo.feedback.reward=0`.
- 회원당 한 번(`member_feedback.member_id` 유일, 원장 키 `feedback:reward`). 피드백 내용은 이 표에서 본다.
- iOS 는 성공 결과의 자동 진행을 시트가 닫힐 때까지 멈춘다(VideoCallView CallResultView).
- Android `com.google.android.play:review` 를 새로 넣었다 — `--offline` 빌드 전에 한 번 온라인으로 받아야 한다.
