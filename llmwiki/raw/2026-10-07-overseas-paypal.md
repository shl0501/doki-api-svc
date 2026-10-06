---
schema_version: "llmwiki-1.0"
id: "RAW-OVERSEAS-PAYPAL-20261007-001"
type: "raw"
title: "Overseas visitors pay with PayPal through PortOne, priced in local currency"
description: "User decision to split payment method by viewer country (KR card, elsewhere PayPal), skip KCP identity for overseas checkout, and keep local prices in app_config"
status: "archived"
source_layer: "raw"
event_type: "decision"
sensitivity: "normal"
synthesis_status: "ingested"
owners:
  - "TBD"
tags:
  - "payment"
  - "paypal"
  - "raw"
related_docs:
  - "../decisions/ADR-0021-portone-payment-integration.md"
  - "../decisions/ADR-0026-app-settings-store.md"
verification: "corroborated"
created_at: "2026-10-07"
updated_at: "2026-10-07"
ingested_into:
  - "../decisions/ADR-0021-portone-payment-integration.md"
  - "../decisions/ADR-0026-app-settings-store.md"
---
# Overseas visitors pay with PayPal through PortOne, priced in local currency

## Raw Input

- 사용자 결정(2026-10-07): 결제수단은 접속 국가로 나눈다. KR 은 지금처럼 KG이니시스 카드, 그 밖은 포트원 V2 를 거친 PayPal.
- 해외 결제는 결제 전 KCP 휴대폰 본인인증을 요구하지 않는다(KCP 는 한국 번호 전용, PayPal 계정은 약관상 성인). 성인 콘텐츠 접근 판정은 바꾸지 않는다.
- 상품은 국내 package id 5(110 크레딧, 1,000원)를 현지 통화로 판다. USD 0.99 / JPY 120 / EUR 0.99 / GBP 0.89 / AUD 1.49 / CAD 1.29, 표에 없는 나라는 USD.
- 가격표와 국가→통화 표는 배포 없이 바꿀 수 있게 `app_config` 에 둔다.
- 인프라 확인: dev·prod 의 `/api/*` 는 CloudFront 관리형 AllViewerExceptHostHeader 정책이라 `CloudFront-Viewer-Country` 가 이미 api-svc 로 넘어온다. ALB 로 직접 오는 요청은 헤더가 없거나 위조될 수 있다.
- 웹(frontend #83)과 맞춘 필드: packages 최상위 `country`·`payment_method`·`payment_available`, prepare 의 `total_amount`(표시 금액)와 `portone_total_amount`(최소 단위 정수).

## Agent Notes

- 금액 단위 근거: `@portone/browser-sdk` 0.1.9 `PaymentRequestBase.totalAmount` 설명이 "해외 통화는 ISO 4217 최소 단위(USD 100배, JPY 1배)"라고 적는다. REST V2 OpenAPI 의 `totalAmount`·`amount.total`·취소 `amount` 는 int64 다.
- 포트원 PayPal 연동 안내: 일반결제는 `loadPaymentUI`(uiType `PAYPAL_SPB`), 상태 반영에 웹훅이 필수, 결제·취소가 비동기로 끝날 수 있다.
- PayPal 의 실제 계약 주체(PayPal Pte. Ltd. 등)는 확인하지 못해 법률 문서에 "PayPal" 로 적었다.

## Required Follow-up

- 포트원 콘솔에서 PayPal 채널을 연결하고 `PORTONE_PAYPAL_CHANNEL_KEY` 를 채운다.
- PayPal 계약 주체를 확인해 결제 제3자 제공 동의의 "PayPal" 표기를 정확한 법인명으로 바꾼다.
