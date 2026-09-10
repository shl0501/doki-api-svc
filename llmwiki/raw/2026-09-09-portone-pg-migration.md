---
schema_version: "llmwiki-1.0"
id: "RAW-PORTONE-PG-20260909-001"
type: "raw"
title: "PortOne PG migration and Danal identity verification"
description: "Raw source for replacing the direct NICEPAY integration with PortOne V2 and adding Danal phone identity verification"
status: "archived"
source_layer: "raw"
event_type: "decision"
sensitivity: "normal"
synthesis_status: "ingested"
owners:
  - "johnhuh619"
tags:
  - "llmwiki"
  - "raw"
  - "payment"
related_docs:
  - "../decisions/ADR-0020-portone-payment-integration.md"
verification: "corroborated"
created_at: "2026-09-09"
updated_at: "2026-09-09"
ingested_into:
  - "../decisions/ADR-0020-portone-payment-integration.md"
---
# PortOne PG migration and Danal identity verification

## Raw Input

포트원(코리아포트원) CS가 2026-09-09 도키랩스 앞으로 보낸 안내가 출발점이다.

- KG이니시스 계약 심사를 진행하려면 **테스트모드 채널 설정 + 결제모듈 호출 구현**이
  선행되어야 한다. 결제창이 뜨는 것을 PG사·카드사가 확인해야 심사가 진행된다.
- 본인인증은 갈래가 둘이다. KG이니시스 통합인증은 테스트모드를 지원하고, **다날
  휴대폰 본인인증은 테스트모드를 지원하지 않아** 계약 후 실상점 정보로만 동작한다.

사용자 결정(대화 중 확인):

- 결제를 포트원으로 **전면 이전**한다. 기존 나이스페이 직연동은 없어진다.
- 본인인증은 **다날 휴대폰 본인인증**으로 간다.
- iOS 앱 결제 화면은 사용자 몫이다. 심사에 필요한 웹 결제 페이지는 에이전트가 만든다.

발견한 사실:

- 나이스페이 연동(약 1,800줄, `052` 마이그레이션 포함)은 **커밋되지 않은 작업 트리
  상태**였다. 운영 키가 없어 어디에도 배포된 적이 없다.
- 포트원 공개 문서 페이지에서는 인증 헤더 형식을 확인할 수 없었다(문서에는 access
  token 방식만 나온다). **포트원 파이썬 서버 SDK 0.21.0 소스**가 실제 규격이었다:
  `Authorization: PortOne {secret}`, base `https://api.portone.io`.
- 빌링키 결제 응답은 `{"payment": {"pgTxId", "paidAt"}}` 뿐이다 — 상태도 금액도 없다.
- 웹훅 본문에는 식별자(`paymentId`·`transactionId`)만 있고 금액·상태가 없다.

## Agent Notes

`event_type: decision`. PG 교체는 결제 contract·보안 경계·스키마에 걸치므로 ADR 대상이다.

ADR-0006(pragmatic layered)과의 관계: 결제 서비스는 라우트가 아니라 서비스 계층에서
`db.commit()` 을 부른다. `moderation` 건과 같은 종류의 편차이며, 여기서는 "돈이 빠지기
전에 흔적을 남긴다"는 요구가 근거다. ADR-0017 에 명시했다.

충돌 없음 — 기존 wiki 문서에 결제 관련 기술이 없었다.

## Required Follow-up

- 다날 계약 후 `PORTONE_IDENTITY_CHANNEL_KEY` 를 채우고 본인인증 경로를 실제로 검증한다
  (테스트모드가 없어 계약 전에는 검증 불가).
- 마이그레이션 `052`·`054` 를 Postgres 에서 up→down→up 왕복 확인한다. 이 세션에서는
  Postgres 가 떠 있지 않아 모델↔마이그레이션 컬럼 대조까지만 했다.
- `ci` 유일 제약(계정 중복 방지) 여부는 제품 정책이 정해진 뒤 결정한다.
