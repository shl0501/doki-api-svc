# 심사 계정 결제 내역 채우기

## 무엇을 바꿨나
심사 계정(`POST /api/v1/auth/review`)이 처음 들어올 때 결제 내역에 충전 1건·사용 2건을 한 번만 남긴다.
쇼츠 구매 내역 문구를 "숏츠 구매: <캡션 첫 줄> (<캐릭터 이름>)" 으로 바꿨다. (브랜치 `feat/review-account-credit-history`)

## 왜
KG이니시스 심사 담당자가 전화로 MY → 결제 내역에 충전·사용·잔액이 보이게 해 달라고 했다.
심사 계정은 실제로 결제하지 않으니 내역이 비어 있었다.

- 충전은 **무상(free) 300** 이다. 돈을 받지 않았으니 유상(paid)으로 적립하면 안 된다(환불 대상·유상
  잔액이 생긴다). 유형은 `충전` 이라 웹에 "크레딧 충전" 으로 보이고, 문구는 "크레딧 충전 300개".
- `payment` 행을 만들지 않는다. 매출·PG 대사·환불·outbox 결제 이벤트는 전부 `payment` 표에서 나오고,
  `credit_history` 를 합산하는 매출 집계는 없다 → 매출로 잡히지 않는다.
- 사용 2건은 가장 싼 전체 이용가 상품을 실제 구매 경로(`purchase_product`)로 산 것이다. 상품이 없으면
  `spend_credits` 로 "숏츠 구매" 50·30 을 남긴다.

## 다음 세션이 알아야 할 것
- 판정은 "이 회원의 credit_history 가 하나라도 있나" 다. 운영 심사 계정이 이미 내역이 있으면 아무 일도 안 한다.
- 되돌리기: 코드만 되돌리면 이미 생긴 내역(충전·구매·권한)은 DB 에 남는다. 지우려면
  `credit_history.reference_type='review_account_seed'` 와 idempotency_key `review-seed-*` /
  `purchase:review-seed-buy-*` 행, 그리고 그 lot·movement·purchase·entitlement 를 함께 정리해야 한다.
- 실패해도 로그인은 막지 않는다(SAVEPOINT 안에서 돌리고 예외는 로그만 남긴다).
