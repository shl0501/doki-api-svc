# 2026-10-02 · 유상 크레딧에 1년 유효기간을 넣었다

## 무엇을 바꿨나

이 브랜치(`feat/paid-credit-expiry`)의 커밋 하나. migration 103 이 운영 설정
`credit.paid_expire_months = 12` 를 넣고, 결제 확정이 유상 lot 에 만료일을 기록한다.
만료 정산과 콘텐츠 구매 환불이 유상 lot 의 만료도 본다. 결제 내역 응답에 유효기간이
실린다.

## 왜

KG이니시스가 크레딧 충전을 포인트 충전(환금성 업종)으로 분류했고, 입점조건이 "결제
시점부터 1년 이내 사용, 미사용분 소멸"이다. 웹 충전 화면은 그렇게 고지하도록 고쳤는데
(frontend `feat/kg-point-charge-terms`) 원장은 유상 lot 을 무기한으로 만들고 있었다.

- 기간은 달력으로 센다. 365일을 더하면 윤일을 건너는 해에 고지한 날보다 하루 먼저 끝난다.
- 만료일은 적립하는 순간 lot 에 박는다. 설정을 바꿔도 이미 산 크레딧의 기한은 그대로다.
- 이미 팔린 유상 크레딧은 건드리지 않는다. 이용약관 제8조 2항이 "표시하지 않은
  유효기간을 사후에 적용하지 않습니다"라고 약속했다.

## 지금 진행 중인 것

- **배포하지 않았다.** 머지하면 CD 가 migration 103 을 돌린다.
- **migration 번호가 겹친다.** `~/Desktop/dokibackend/api-svc-story-romance` 에 다른 세션이
  만들고 있는 `103_interactive_stage_intro.py` 가 커밋되지 않은 채 있고, 그것도
  `down_revision = 102_enable_preregister_offer` 다. 둘 중 나중에 머지하는 쪽이 번호와
  `down_revision` 을 104 로 옮기고 `tests/migrations/test_clean_rollout_chain.py` 의 head
  단언을 고쳐야 한다. 그대로 둘 다 머지하면 alembic head 가 둘이 되어 배포가 멈춘다.
- 이용약관 제8조 2항 첫 문장("유상 크레딧에는 유효기간을 두지 않습니다")은 그대로다.
  통신판매업 신고번호가 나와 약관을 재게시할 때 함께 고친다.
- backend2 작업 트리의 해외카드 채널 변경(다른 세션, 미커밋)은 포인트 충전 업종에서 쓸 수
  없다고 안내받았다. KG 답을 받기 전에는 운영에 올리지 않는다.

## 다음 세션이 알아야 할 것

- 웹보다 **이 PR 을 먼저** 배포한다. 웹이 먼저 나가면 화면은 1년이라 말하는데 그 사이
  결제된 크레딧은 무기한으로 적립된다.
- 기한을 없애려면 `app_config` 의 `credit.paid_expire_months` 를 0 으로 바꾼다. 이후
  결제분부터 무기한이고, 이미 박힌 만료일은 남는다.
- 되돌리기: 이 커밋을 revert 하고 배포한다. `alembic downgrade` 는 설정 행만 지운다.
  revert 뒤에도 이미 만료일이 박힌 lot 은 남는데, 만료 정산이 다시 무상만 보게 되므로
  소멸하지 않는다.
- `_record_expired_free_lots` 는 `_record_expired_lots` 로 이름이 바뀌었다. 무상만 만료된
  내역의 사유 문구("무료 크레딧 유효기간 만료")는 그대로 두었다.
- `python scripts/llmwiki maintain --fix-catalog` 는 `raw/index.md` 전체를 다시 정렬하고
  남이 쓴 설명 몇 줄을 일반 문구로 바꾼다. 쓰지 않고 한 줄만 손으로 넣었다.
