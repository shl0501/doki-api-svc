# 2026-09-19 — 본인인증 채널 KCP 확정 + 결제 성인인증 게이트

## 무엇을 바꿨나

(아직 커밋 전 — 작업 트리에 있음. 현재 브랜치 `feat/consent-source-android` 는 다른
세션의 브랜치라, 커밋할 때는 별도 브랜치를 파고 아래 파일만 담을 것)

- 본인인증 채널을 **KCP 로 확정** (다날 안 씀). ADR-0021 에 2026-09-19 개정으로 기록.
- `PAYMENT_ADULT_REQUIRED` 설정 추가 (`app/config.py`, 기본 false).
  켜면 `/payments/prepare` 와 `/payments/billing/charge` 가 본인인증을 마친
  성인(연 나이 19+)만 통과시킨다 (`require_adult_member`, `app/api/routes/payments.py`).
- 거절 코드 둘: `IDENTITY_VERIFICATION_REQUIRED`(인증 전 → 클라이언트가 인증 화면으로
  안내), `ADULT_REQUIRED`(인증했지만 미성년). 웹 RechargeSheet 는 전자를 이미 처리한다
  (`frontend-web-payment/WEB/src/pages/my/RechargeSheet.tsx:154`) — 웹 변경 없음.
- 게이트만 켜고 본인인증 채널이 비면 부팅에서 거절 (config 검증).
- 다날 언급 docstring·테스트를 KCP 로 정리. 테스트 6건 추가(게이트 4 + config 1 +
  기존 이름 변경 1).

## 왜

성인인증 저장(member_identity)과 웹 인증 플로우는 이미 있었지만, **집행하는 곳이
서버에 없었다** — 웹이 기다리던 `IDENTITY_VERIFICATION_REQUIRED` 를 내보내는 코드가
0곳이었다. 판정은 기존 `services.identity.is_adult`(연 나이, 청소년보호법) 재사용.

## 지금 진행 중인 것

- 커밋 안 됨. 작업 트리에는 다른 세션의 consent-source-android 변경
  (auth·gallery·shorts·`056_paid_content_flag` 마이그레이션 등)이 함께 있다.
  `tests/migrations/test_clean_rollout_chain.py` 실패는 그 세션의 056 head 분기
  때문이고 이 작업과 무관하다.

## 복구 이력 (2026-09-19 오후)

다른 세션이 main 을 머지하며 이 작업(미커밋)이 `stash@{0}: pre-merge-backend-2026-09-19`
로 밀려났다. 머지된 HEAD(86c4832) 위에 전부 다시 적용했다 — prepare 가
`prepare_payment` 서비스 + Idempotency-Key 헤더로 리팩터링된 것에 맞춰 게이트를
다시 끼웠고, 관련 테스트 83건 통과 확인. **stash@{0} 에는 다른 세션의 kakao/consent
미커밋 작업도 같이 들어 있으니 지우지 말 것.**

## 다음 세션이 알아야 할 것

- **KCP 채널 키가 아직 없다.** 포트원 콘솔에서 KCP 휴대폰 본인인증 계약이 열리면
  채널 키를 발급받아 `env-payment-config/<env>/api-svc/.env` 에
  `PORTONE_IDENTITY_CHANNEL_KEY=` 로 넣고 api-svc 재배포. 그 다음에야
  `PAYMENT_ADULT_REQUIRED=true` 를 넣는다 — 순서를 바꾸면 부팅이 거절한다(의도된 것).
- 계약 전 로컬/개발 검증은 KG이니시스 통합인증 공용 테스트 MID 채널로 가능
  (`.env.example` 주석 참고). 로컬 `backend2/.env` 에는 이미 채널 키가 하나 들어 있다.
- 되돌리기: `PAYMENT_ADULT_REQUIRED` 줄을 빼면(기본 false) 게이트가 사라진다.
  스키마 변경 없음.
