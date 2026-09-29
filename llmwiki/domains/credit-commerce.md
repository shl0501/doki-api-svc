---
schema_version: "llmwiki-1.0"
id: "DOMAIN-CREDIT-COMMERCE-001"
type: "domain"
title: "Credit Commerce Domain"
description: "Operational invariants for credit lots, product purchase, paid-content entitlement, expiry, and refund"
status: "draft"
owners:
  - "TBD"
tags:
  - "domain"
  - "credit"
  - "commerce"
applies_to:
  - "app/services/credit"
  - "app/models/credit"
  - "app/api/routes/products.py"
  - "app/api/routes/shorts.py"
  - "app/api/routes/characters.py"
source_refs:
  - kind: "raw"
    path: "llmwiki/raw/2026-09-18-credit-commerce-and-free-credit.md"
  - kind: "raw"
    path: "llmwiki/raw/2026-09-25-special-clip-purchase-access.md"
related_docs:
  - "../decisions/ADR-0022-credit-commerce.md"
verification: "corroborated"
created_at: "2026-09-18"
updated_at: "2026-09-29"
review_after: "2027-03-18"
---
# Credit Commerce Domain

## Sources Of Truth

- 현재 표시 잔액: `user_credit` 캐시.
- 실제 잔여 출처·만료: `credit_lot`.
- 사건별 증감: `credit_history`.
- 사건↔lot 연결: `credit_lot_movement`.
- 판매 가격·활성 상태: `product`.
- 구매 당시 계약: `member_product_purchase` snapshot.
- paid 쇼츠 재생 권한: revoked되지 않은 `member_shorts_entitlement`.
- paid 특별행동 영구 재생 권한: `member_special_clip_entitlement`.

`user_credit.total_credit = paid_credit + free_credit`이고 모든 잔액은 0 이상이어야 한다.
wallet과 lot이 어긋나면 구매를 중단한다. 한쪽을 조용히 정답으로 채택하지 않는다.

## Purchase Contract

`POST /api/v1/products/{product_id}/purchase`는 Bearer 인증과 8~64자
`Idempotency-Key`를 요구한다. 본문은 `expected_credit_price`,
`expected_price_version`뿐이다. 성공하면 구매 id, 실제 유/무료 소비량, 남은 잔액,
해금된 쇼츠 id를 반환한다.

- 402 `INSUFFICIENT_CREDIT`: 만료 반영 뒤 잔액 부족.
- 404 `PRODUCT_NOT_FOUND`: 상품 없음.
- 409 `PRICE_CHANGED`: 화면 가격/버전이 서버와 다름.
- 409 `PRODUCT_NOT_AVAILABLE`: 비활성 또는 판매 기간 밖.
- 409 `IDEMPOTENCY_KEY_REUSED`: 같은 키를 다른 상품에 사용.
- 409 `ALREADY_OWNED`/`PARTIALLY_OWNED`: 중복 또는 bundle 부분 소유.

같은 키·같은 상품 재요청은 기존 구매를 반환하며 잔액을 다시 차감하지 않는다.

`POST /api/v1/characters/{character_id}/special-clips/{asset_ref}/purchase`도 Bearer 인증과
8~64자 `Idempotency-Key`를 요구한다. `asset_ref`는 `clip:{id}` 또는 `action:{id}`이고,
본문의 `expected_credit_price`는 stale UI 탐지값이다. 실제 가격은
`app_config.price.call_action_cost`(초기값 10)이고 행이 없거나 값이 1 미만이면
`409 SPECIAL_CLIP_PRICE_UNAVAILABLE`로 거절하며(ADR-0026) 한 transaction에서 lot 소비, history,
구매 snapshot 성격의 entitlement를 함께 만든다. 같은 회원·같은 영상은 영구 해금되며 재시도나
재구매로 다시 차감하지 않는다.

`POST /api/v1/characters/{character_id}/photos/{photo_id}/unlock`은 유료 채팅 사진을 크레딧으로
해금한다. 같은 얼개다. Bearer 인증과 8~64자 `Idempotency-Key`를 요구하고 본문의
`expected_credit_price`로 화면의 가격이 옛 것인지 확인한다. 가격은 사진마다 다르며
`character_photo.unlock_cost`가 갖는다. 한 transaction에서 lot 소비, history, `member_photo_unlock`
행을 함께 만들고 그 행이 history를 가리킨다.

- 402 `INSUFFICIENT_CREDIT`: 잔액 부족. 해금 기록을 남기지 않는다.
- 404 `PHOTO_NOT_FOUND`: 사진이 없거나 다른 캐릭터의 사진이다.
- 409 `PRICE_CHANGED`: 기대 가격과 실제 가격이 다르다.
- 409 `PHOTO_PRICE_UNAVAILABLE`: 유료로 표시됐는데 가격이 없다. 공짜로 풀지 않는다.
- 409 `IDEMPOTENCY_KEY_REUSED`: 같은 키가 다른 사진의 해금에 이미 쓰였다.

이미 푼 사진은 어떤 키로 다시 요청해도 차감 없이 돌려준다(`(member_id, character_photo_id)` 유일
제약). 무료 사진은 차감도 기록도 없이 URL만 돌려준다. 2026-09-29 이전에는 이 경로가 해금 기록만
남기고 크레딧을 빼지 않았다.

## Free Credit Lifecycle

적립 때 유료와 무료는 별도 lot으로 만든다. `bonus_expire_days=0`은 만료 없음이다.
소비 전 만료 lot을 0으로 만들고 `만료` history/movement를 남긴다. 소비 순서는 유효한
무료 만료일 오름차순, 만료 없는 무료, 유료 id 오름차순이다.

콘텐츠 구매 환불은 원래 소비 movement를 따라 같은 lot으로 되돌린다. 이미 만료된 무료
몫은 복원하지 않고, 유료와 아직 유효한 무료만 복원한다. 권한은 같은 transaction에서
revoked 처리한다.

## Content Delivery

캐릭터가 `ADULT`이면 Content Access Domain의 연령 자격을 먼저 만족해야 한다. 연령 자격은
구매 권한을 대신하지 않고 구매 권한도 연령 자격을 우회하지 않는다.

무료 쇼츠는 기존처럼 URL을 응답한다. paid 쇼츠는 활성 entitlement가 있을 때만 원본과
재생 variants를 응답한다. 썸네일과 상품 메타데이터는 잠긴 상태에서도 노출할 수 있다.
primary 상품이 빠진 paid 쇼츠는 fail-closed로 URL을 숨긴다.

`character_clip.access_tier`와 레거시 `character_action.access_tier`가 `paid`이면 특별행동
entitlement가 없을 때 URL을 숨긴다. 목록은 `locked`, `lock_reason`, `owned`, `credit_price`,
`asset_ref`를 제공한다. 자동 재생용 `/call-clips`에서는 유료·성인 특별행동을 아예 제외한다.
특별행동에는 기간제·환불 상태가 아직 없으며 구매는 영구 권한이다.
