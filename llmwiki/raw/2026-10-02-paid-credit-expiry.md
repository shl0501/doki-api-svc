---
schema_version: "llmwiki-1.0"
id: "RAW-PAID-CREDIT-EXPIRY-20261002-001"
type: "raw"
title: "One-year expiry on purchased credits for the KG Inicis point-charge terms"
description: "KG Inicis classified credit top-up as point charging on 2026-10-02 and required a one-year usage limit; the user chose to proceed, so purchased credit lots now carry an expiry"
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
  - "payment"
  - "expiry"
related_docs:
  - "../domains/credit-commerce.md"
  - "../decisions/ADR-0026-app-settings-store.md"
verification: "corroborated"
created_at: "2026-10-02"
updated_at: "2026-10-02"
ingested_into:
  - "../domains/credit-commerce.md"
  - "../decisions/ADR-0026-app-settings-store.md"
---
# One-year expiry on purchased credits for the KG Inicis point-charge terms

이 문서는 2026-10-02 KG이니시스가 알려 온 포인트 충전 입점조건과, 그에 따라 유상 크레딧에
유효기간을 넣기로 한 결정의 원문 근거다.

## Raw Input

KG이니시스 온라인계약팀이 2026-10-02 에 회신한 내용은 다음과 같았다.

- 결제는 앱이 아니라 웹으로 확인됐고 `dev.dokilabs.com` 을 심사한다.
- 크레딧 충전은 포인트 충전(환금성 업종)으로 본다. 입점조건은 다음과 같다.
  - 충전 페이지에 "충전 소진기한은 결제한 시점부터 1년 이내이며 미사용 포인트는 소멸됨"을 명시한다.
  - 사이트 하단에 민원책임 고지와 민원담당자를 적는다.
  - 결제수단은 신용카드 단건 결제만 된다. 계좌이체, 가상계좌, 간편결제, 할부, 해외카드,
    글로벌결제, 정기결제는 쓸 수 없다.
  - 월 1회 정산하고, 월 정산한도는 보증보험 가입 금액의 6분의 1이다.

사용자는 같은 날 이 조건으로 진행하라고 했다.

## Decisions Made While Implementing

- 유효기간은 일수가 아니라 달력으로 센다. 운영 설정 `credit.paid_expire_months` 를 두고 처음
  값은 12 다. 365일을 더하면 윤일을 건너는 해에 고지한 날보다 하루 먼저 끝난다.
- 만료일은 적립하는 순간 lot 에 박는다. 설정을 나중에 바꿔도 이미 산 크레딧의 기한은 구매
  화면에 고지한 그대로다.
- 이미 팔린 유상 크레딧에는 기한을 씌우지 않는다. 이용약관 제8조 2항이 "표시하지 않은
  유효기간을 사후에 적용하지 않습니다"라고 약속했다. 기존 lot 의 `expires_at` 은 비워 둔다.
- 만료 정산은 무상만 보던 것을 유상까지 넓혔다. 소비는 기한이 있는 유상을 기한 없는 유상보다
  먼저 쓴다.
- 결제 내역 응답에 적립된 크레딧의 유효기간을 싣는다. 유상과 무상의 기한이 다르면 유상 것을 낸다.

## Open Points

- 이용약관 제8조 2항의 첫 문장은 아직 "유상 크레딧에는 유효기간을 두지 않습니다"이다. 같은 항이
  구매 화면에 표시한 유효기간은 허용하지만, 통신판매업 신고번호가 나와 약관을 재게시할 때 함께
  고친다.
- 약관의 정기결제 조항과 backend2 에서 진행 중이던 해외카드 채널은 포인트 충전 업종에서 쓸 수
  없다고 안내받았다. KG이니시스에 가능 여부를 문의했고 답을 받지 못했다.
- 할부 차단을 결제 요청에서 해야 하는지 KG이니시스에 문의했고 답을 받지 못했다.
