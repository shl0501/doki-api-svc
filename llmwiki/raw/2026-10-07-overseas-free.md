---
schema_version: "llmwiki-1.0"
id: "RAW-OVERSEAS-FREE-20261007-001"
type: "raw"
title: "Overseas viewers use every credit-priced item for free"
description: "User decision on 2026-10-07 that overseas (non-KR) viewers use all credit-priced content for free during early marketing, behind the pricing.overseas_free switch"
status: "archived"
source_layer: "raw"
event_type: "decision"
sensitivity: "normal"
synthesis_status: "ingested"
owners:
  - "TBD"
tags:
  - "credit"
  - "commerce"
  - "region"
related_docs:
  - "../domains/credit-commerce.md"
verification: "corroborated"
created_at: "2026-10-07"
updated_at: "2026-10-07"
ingested_into:
  - "../domains/credit-commerce.md"
---
# Overseas viewers use every credit-priced item for free

이 문서는 2026-10-07 해외 접속자 무료 정책을 요청한 원문 근거다.

## Raw Input

- 초반 마케팅을 위해 해외(KR 아님) 접속자는 크레딧이 드는 모든 것(유료 숏츠·갤러리, 특별행동,
  사진 해금, 상품 구매, 통화 비용)을 무료로 쓴다. 한국(KR)은 그대로 유료다.
- 관계 조건(여자친구 단계)·성인 게이트(국내 본인인증 / 해외 자기 신고)는 그대로 둔다. 무료가
  되는 것은 크레딧·가격뿐이다.
- 무료로 연 것은 구매·영구 소장 기록을 남기지 않는다. 나중에 유료로 돌리면 다시 잠겨야 한다.
- 웹은 해외 접속자에게 충전 버튼·가격·결제 화면(PayPal 포함)을 보이지 않는다. 백엔드 PayPal·인앱결제
  코드는 그대로 둔다.
- 배포 없이 끄고 켜도록 `app_config.pricing.overseas_free`(bool, 기본 true).
- 접속 국가는 이미 있는 판정(`viewer_location`, `current_viewer_region()`)을 쓴다.

## Implementation Notes

- 판정은 `app/services/pricing.py` 의 `viewer_pays_nothing()` 하나다. 행이 없거나 값이 틀리면 유료로 본다.
- 통화(콜) 크레딧 비용은 코드에 없다(통화는 크레딧을 쓰지 않는다). 바꿀 것이 없었다.
- VPN 으로 해외에서 접속한 것처럼 보이면 한국 사용자도 무료가 된다. 수용한 위험이다.
