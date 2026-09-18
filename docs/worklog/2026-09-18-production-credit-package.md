# 2026-09-18 · 운영 결제 테스트용 크레딧 패키지

운영의 기존 `credit_package` 1~4번은 가격이 0인 설계 전 placeholder라 포트원 주문을
만들 수 없다. 기존 행을 수정하면 이미 생성된 주문과 콘텐츠 스냅샷의 의미가 바뀌므로,
새 ID 5로 다음 패키지를 추가했다.

- 결제 금액: 1,000원
- 유료 크레딧: 100
- 무료 보너스 크레딧: 10
- 사용자에게 보이는 합계: 110

배포 절차의 `python -m scripts.seed load`는 PK가 이미 있는 행을 건너뛰고 ID 5만 넣는다.
또한 `GET /api/v1/credits/packages`는 `price <= 0` 또는 유료 크레딧이 없는 placeholder를
숨긴다. 따라서 배포 후 목록에는 실제로 결제 준비가 가능한 패키지만 보인다.

이 패키지는 포트원 실결제용이다. `POST /api/v1/payments/prepare`에
`{"credit_package_id": 5}`를 보내면 서버가 1,000원을 사전등록하고, 결제 확정 후
100 paid + 10 free lot을 원장과 지갑에 함께 적립한다.
