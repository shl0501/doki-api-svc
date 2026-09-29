---
schema_version: "llmwiki-1.0"
id: "ADR-0022"
type: "decision"
title: "Atomic Credit Commerce and Server-Owned Content Entitlements"
description: "Use server-priced products, lot-level credit accounting, idempotent atomic purchase transactions, and server-owned entitlements for paid content"
status: "draft"
owners:
  - "TBD"
tags:
  - "decision"
  - "credit"
  - "commerce"
  - "entitlement"
applies_to:
  - "app/services/credit"
  - "app/api/routes/products.py"
  - "app/api/routes/shorts.py"
  - "app/api/routes/characters.py"
  - "app/models/credit"
source_refs:
  - kind: "raw"
    path: "llmwiki/raw/2026-09-18-credit-commerce-and-free-credit.md"
  - kind: "raw"
    path: "llmwiki/raw/2026-09-25-special-clip-purchase-access.md"
related_docs:
  - "ADR-0006-pragmatic-layered.md"
  - "ADR-0021-portone-payment-integration.md"
  - "../domains/credit-commerce.md"
verification: "corroborated"
created_at: "2026-09-18"
updated_at: "2026-09-25"
review_after: "2027-03-18"
---
# Context

충전 결제는 크레딧을 지급하지만, 콘텐츠를 살 때 크레딧을 안전하게 소비하고 다음 접속에도
권한을 유지하는 경로는 없었다. `shorts.unlock_cost`는 표시값뿐이었고 paid 쇼츠의 원본
URL도 익명 사용자에게 그대로 내려갔다. 무료 크레딧은 lot과 만료일은 있었지만 소비·만료
정책과 어느 lot을 썼는지 보여 주는 연결 기록이 없었다.

# Decision

실제 판매 단위와 가격의 정본은 `product`다. `shorts.unlock_cost`는 구 클라이언트와 관리
화면을 위한 표시 캐시로만 남긴다. `product_shorts`로 한 상품이 여러 쇼츠를 묶을 수 있고,
각 쇼츠의 primary offer는 하나만 둔다.

상품 구매는 다음을 한 DB transaction으로 처리한다.

1. 회원 `user_credit` 행을 `FOR UPDATE`로 잠근다.
2. 회원 범위 `Idempotency-Key` 재시도를 확인한다.
3. 활성 상품·판매 기간·예상 가격·`price_version`을 재검증한다.
4. 만료 무료 lot을 원장과 잔액에서 제거한다.
5. 무료 크레딧을 만료 임박순으로 먼저 쓰고, 유료 크레딧을 FIFO로 쓴다.
6. `credit_history`와 `credit_lot_movement`를 기록한다.
7. 구매 시점 상품명·가격·버전·유무료 사용량을 `member_product_purchase`에 박는다.
8. `member_shorts_entitlement`를 만든다.

어느 한 단계라도 실패하면 전부 롤백한다. HTTP route가 마지막에 한 번만 commit한다.

paid 쇼츠 원본 주소는 서버 권한으로 보호한다. 로그인 여부와 무관하게 활성 entitlement가
없으면 `video_url=null`, `variants={}`로 응답한다. 클라이언트 자물쇠 UI는 보조 표현이지
접근 통제가 아니다.

특별행동은 기존 credit lot 원장을 재사용하되 별도 판매 계약을 둔다. 가격 정본은
`app_config.price.call_action_cost`(초기 10)이고 코드에는 대신 쓸 값이 없어 행이 없으면
구매를 거절하며(ADR-0026), `member_special_clip_entitlement`가 신규
`character_clip` 또는 레거시 `character_action` 중 정확히 하나를 가리킨다. 구매 route는
회원 wallet 잠금, 멱등성, 서버 가격, 영상 소유 캐릭터, 성인 자격을 확인하고 크레딧 차감과
영구 entitlement를 한 transaction으로 커밋한다. 권한이 없거나 성인 자격이 없으면 원본 URL을
응답하지 않는다.

# Free Credit Rules

- 무료 크레딧을 유료보다 먼저 쓴다.
- 무료끼리는 `expires_at ASC`, 만료일 없는 무료는 그 뒤, 같은 조건이면 lot id 순이다.
- 만료된 lot은 구매에 사용할 수 없다. 잔액 조회와 구매 시 lazy settlement한다.
- 환불은 소비 movement가 가리킨 원래 lot으로 복원한다.
- 환불 시점에 이미 만료된 무료 lot은 복원하지 않는다. 환불로 만료일을 우회하지 않는다.
- wallet 합계와 lot 합계가 다르면 임의 보정하거나 음수로 만들지 않고 거래를 실패시킨다.

# Concurrency And Idempotency

같은 회원의 모든 원장 쓰기는 wallet 행을 첫 잠금으로 삼는다. 따라서 두 구매, 충전과 구매,
만료와 구매가 같은 회원에게 동시에 와도 잔액 갱신이 직렬화된다. 회원별 idempotency key와
회원-쇼츠 권한 UNIQUE가 마지막 방벽이다. 같은 키를 다른 상품에 재사용하면 409다.

프론트가 보내는 가격은 결제 금액의 정본이 아니라 stale UI 탐지값이다. 실제 차감액은 항상
DB product에서 읽는다. 화면 가격이나 버전이 다르면 새 가격을 담은 409를 반환하고 차감하지
않는다.

# Accepted Downsides And Technical Debt

- 상품 생성·가격 변경용 backoffice API/UI는 아직 없다. migration은 기존 paid 쇼츠를
  1편짜리 legacy 상품으로 승격하고, 이후 product/product_shorts는 콘텐츠 seed
  export/load 대상에 포함된다.
- 환불 서비스는 내부에 있지만 고객용/관리자용 공개 라우트는 정책 확정 전 열지 않았다.
- 만료는 조회·구매 시 확정된다. 사용자가 오래 돌아오지 않으면 캐시 잔액은 DB 안에서
  잠시 과대 표시될 수 있으나, 소비에는 절대 쓰이지 않는다. 운영 배치가 필요해지면 같은
  settlement 함수를 worker에서 호출한다.
- bundle에 이미 일부 보유한 콘텐츠가 있으면 할인 계산 없이 409로 막는다. 부분 소유 가격
  정책이 정해질 때까지 전액 재결제하지 않는다.
- 특별행동은 현재 영구 해금만 지원한다. 환불·회수·기간제 권한과 영상별 개별 가격은 후속이다.

# Must Preserve

- 콘텐츠 가격과 활성 여부는 서버 상품이 결정한다.
- 잔액·lot·history·purchase·entitlement는 한 transaction에서 움직인다.
- 무료 우선·만료 임박순 소비와 원래 lot 환불을 보존한다.
- paid 원본 URL은 활성 entitlement 없이 응답하지 않는다.
- 동일 idempotency key 재시도는 추가 차감하지 않는다.
- 구매 시점 가격 snapshot은 상품 가격 변경 뒤에도 수정하지 않는다.
- 특별행동도 성인 자격을 차감 전에 검사하며, 권한 없는 응답에 원본 URL을 넣지 않는다.

# Evidence

- `tests/routes/test_product_purchase_api.py` — 무료 우선, 가격 변경, 잔액 부족, 멱등 재시도,
  URL 차단, 만료·환불, lot 감사.
- `tests/migrations/test_credit_commerce_migration.py` — PostgreSQL upgrade/downgrade와 legacy
  paid 쇼츠 상품 backfill.
- migration `082_credit_commerce`.
- `tests/routes/test_public_character_assets.py` — 영상별 URL 차단, 성인 선검사, 10크레딧 차감,
  멱등 재시도와 해금 후 URL 노출.
- migration `097_special_clip_entitlement`.

# Reconsider When

- 구독·기간제 권한이나 bundle 부분 소유 할인이 필요할 때.
- 무료 크레딧 종류별 소멸·환불 정책이 달라질 때.
- 운영 만료량이 커져 lazy settlement만으로 조회 비용이 커질 때.
