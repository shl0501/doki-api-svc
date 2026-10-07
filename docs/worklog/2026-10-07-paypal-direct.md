# 2026-10-07 해외 결제: PayPal 직접 연동

## 무엇을 바꿨나
- api-svc #93: PayPal REST(Orders v2) 직접 연동, 마이그레이션 123(201~204 해외 가격). `pricing.overseas_free` 는 건드리지 않는다(앱 해외 무료 전용으로 남는다)
- frontend #94: 해외 충전 시트가 PayPal JS SDK 버튼을 그린다
- .env `chore/paypal-direct-keys`: dev `PAYPAL_CLIENT_ID/SECRET/ENVIRONMENT=live` (사용자가 푸시)
- infra: dev CloudFront api-alb 오리진에 `X-Origin-Verify` 적용(2c317a4 plan 그대로 apply). 해외 판별이 처음으로 동작한다

## 왜
- 포트원 PayPal 채널 계약을 기다리지 않고 오늘 해외 결제를 받기 위해서
- PayPal·Lemon Squeezy·Paddle 은 노골적 성인 콘텐츠를 금지한다. 노출·성행위가 없다는 전제로 PayPal 을 쓴다.
  해외 18+ 확인 창 문구는 "성인용" → "18세 이상 이용가"(frontend #92)

## 지금 진행 중인 것
- 세 PR 머지·배포 순서: .env → api-svc #93 → frontend #94. #93 이 먼저 나가면 키가 없어 해외는 포트원 경로(채널 없음 → 결제 닫힘)
- PayPal 건 환불은 아직 API 없이 PayPal 대시보드에서 한다(자기 취소는 409 REFUND_VIA_SUPPORT)

## 다음 세션이 알아야 할 것
- 돈은 서버 capture 때 빠진다. 승인 뒤 complete 가 안 오면 돈이 안 빠진다(웹훅 불필요)
- 웹은 따로 "너에게만·유료 쇼츠만 유료, 나머지 무료 + 하루 한도" 설계로 간다(후속 PR)
- PayPal 키를 바꿀 때 Sandbox 키는 이 Client ID 로 401 이다 — Live 전용
