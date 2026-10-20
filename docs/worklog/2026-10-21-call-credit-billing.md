# 2026-10-21 통화 크레딧·가입 보너스·여자친구 전용 특별행동 (api-svc)

## 무엇을 바꿨나

통화 도전 값·여자친구 통화 분 과금·가입 보너스·특별행동 여자친구 잠금과 private 가격을 넣었다 — `d6284e3` (브랜치 `feat/call-credit-billing`).

## 왜

대표 지시와 웹·iOS·Android 공통 계약(경로 `POST /api/v1/calls/{call_id}/tick`, 코드 `INSUFFICIENT_CREDIT`·`GIRLFRIEND_REQUIRED`·`girlfriend_required`, 필드 `billing`·`billed_until`·`billed_minutes`·`per_minute`·`credit_balance`·`girlfriend`·`locked_reason`). 세 클라이언트가 같은 계약으로 동시에 만든다 — 이름을 바꾸면 셋이 깨진다.

- 분 과금은 "앞으로 1분씩 산다". 떠나 있는 시간은 아무도 tick·턴을 부르지 않으므로 받지 않는다.
- 여자친구 통화 판정은 판에 묶인 챕터(`character_stage_id`)가 먼저다. 게이트 챕터 판이 마지막 턴에 합격해도 분 과금 통화가 되지 않는다.
- 웹도 앱과 같은 규칙. 해외 무료(`pricing.overseas_free`)만 앱 전용이다.

## 지금 진행 중인 것

- 클라이언트(웹·iOS·Android)가 402·tick·billing·girlfriend_required 를 다루는 작업이 병행 중이다. 서버를 먼저 배포하면 옛 앱은 크레딧 부족 시 일반 실패로 보이고, 특별행동은 여자친구 전 회원에게 바로 잠긴다.
- migration 147 은 어느 DB 에도 적용하지 않았다. 배포하지 않았다.

## 다음 세션이 알아야 할 것

- 과금 끄기: `UPDATE app_config SET value='0' WHERE key IN ('price.call_credit_cost','price.girlfriend_call_per_minute','promo.signup_bonus_credits');` (돈이 움직이는 자리는 트랜잭션에서 바로 읽는다).
- 되돌리기: `alembic downgrade 146_four_action_tab_labels` 는 출석 표·두 컬럼·여덟 행을 지운다(출석 기록도 사라진다).
- MY 탭 출석 보상(`GET/POST /api/v1/members/me/attendance`, `member_attendance`)도 같은 147 에 들어 있다. 끄기: `promo.attendance.enabled` 를 `false`.
- 147 다음 마이그레이션은 `down_revision = "147_call_credit_billing"` 이고 `tests/migrations/test_clean_rollout_chain.py` 끝의 head 단언도 함께 고친다.
- 스위트 설정 시드(`tests/app_settings_seed.py`)는 통화·가입 가격을 0 으로 둔다. 과금 테스트는 `tests/routes/test_call_credit.py` 가 켜고 본다.
- 이 사본(sparse worktree)에서 data/ 를 읽는 테스트 24개는 기준선부터 실패한다(데이터 미체크아웃). 이번 변경과 무관하다.
