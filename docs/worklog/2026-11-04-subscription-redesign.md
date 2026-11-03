# 구독 화면 개편 · 문구 DB화(6개 언어) · 상위 플랜 변경

## 무엇을 바꿨나
- api-svc: 마이그레이션 180 `180_subscription_ui_copy`(구독 화면 문구 61줄을 `ui.copy` 에 ko·en·ja·hi·es·yue 로), 구독 중 상위 플랜만 `prepare` 허용(`routes/subscriptions.is_upgrade`, 응답 `change: "upgrade"`), `docs/subscriptions.md` Plan Change. 커밋은 이 문서와 같은 커밋.
- frontend(Android) `feat/android-subscription-redesign`: 월 구독 시트 개편(카드 선택 + 버튼 하나, "크레딧으로 쓰면 ~~가격~~ · N% 아낌"), MY 구독 입구 강조 카드 / 구독 중 "오늘의 무료" 카드, 보조 링크 맨 아래 작은 글씨 + 해지 전 확인 창, Google Play 교체 결제(`CHARGE_FULL_PRICE`)로 상위 플랜 변경, 통화 크레딧 동의 문구의 단가를 `{price}` 자리로.

## 왜
- 사용자 지시(2026-11-04): 정기결제 화면을 앱과 맞게 새로 디자인, 보이는 글자는 전부 DB(서버 문구표)로, 번역까지. 앱에 광둥어 번역이 없어 서버 표로 채운다.
- "원가에서 N% 할인"처럼 보이던 표시는 실제 원가가 아니라 크레딧 환산값이라 표시광고·Play 정책 위험이 있어 "크레딧으로 쓰면 / 아낌" 으로 바꿨다(숫자는 그대로).
- 해지 링크는 숨기지 않고 덜 강조만 했다. 해지 방해는 전자상거래법(다크패턴, 2025-02 시행)·Play 정책 위반이라 해지까지 한 번에 닿게 둔다.
- 상위 플랜은 즉시·전액 결제(A안, 사용자 확정). 기존 sync 가 새 토큰의 `linkedPurchaseToken` 으로 옛 토큰을 superseded 하고 새 주문에 새 플랜 크레딧을 주는 구조라 그대로 맞는다.

## 지금 진행 중인 것
- 실제 Play 라이선스 테스트(Daily 구독 → Plus 변경)는 아직. 판매(`sales_enabled`)·기능(`SUBSCRIPTION_ALLOWANCE_ENABLED`) 둘 다 꺼진 상태라 실사용자에게는 문구표의 광둥어만 보인다.
- 하위 플랜 변경(deferred)은 열지 않았다 — 새 토큰의 주문 대조가 실결제로 검증되지 않았다.

## 다음 세션이 알아야 할 것
- `ui.copy` 열쇠는 안드로이드 코드의 한국어 원문이다. 앱 문구를 고치면 열쇠도 바뀌어 서버 표가 못 찾는다. 문자열에 값을 박지 말고 `{name}` 자리로 둔다.
- 180 은 운영자가 이미 적은 열쇠를 덮지 않고, downgrade 는 이 파일 값 그대로인 열쇠만 지운다.
- "크레딧 충전" 열쇠는 화면마다 영어가 달라(Top up credits / Credit packs) 표에 넣지 않았다.
- 다른 기기·다른 Google 계정에서 산 구독은 이 기기에서 교체 결제를 열 수 없다(옛 토큰을 못 찾음).
