---
schema_version: "llmwiki-1.0"
id: "RAW-MONTHLY-SUBSCRIPTIONS-20261104-001"
type: "raw"
title: "Monthly Subscriptions and Separate Daily Allowances"
description: "Requested monthly Play subscriptions, daily quotas, purchase consent and compatibility safeguards"
status: "archived"
source_layer: "raw"
event_type: "intent"
sensitivity: "normal"
synthesis_status: "ingested"
owners:
  - "TBD"
tags:
  - "credit"
  - "subscriptions"
related_docs:
  - "../domains/credit-commerce.md"
verification: "corroborated"
created_at: "2026-11-04"
updated_at: "2026-11-04"
ingested_into:
  - "../domains/credit-commerce.md"
---
# Monthly Subscriptions and Separate Daily Allowances

## Raw Input

사용자는 월 구독 세 상품, 국가별 가격, 실제 혜택 대비 절약률 표시, 구독·환불·서비스 종료 조건 및 Android 구매 화면을 요청했다. 최저 상품은 5900원, 다음은 9900원이며 상위 상품은 19900원으로 준비한다. 통화 시간과 지갑 크레딧은 분리한다. dev가 실서비스이므로 새 앱 전 기존 회원의 통화·결제를 유지해야 한다.

## Agent Notes

일일 문자·통화 쿼터는 한국시간 자정 초기화하고 월별 지갑 지급은 Google 성공 주문마다 한 번만 반영한다. 통화 무료분 뒤 유료 전환에는 별도 동의가 필요하다. 구독 약관 동의 이력은 가입 필수 약관과 분리한다. Google 검증·원장 처리 및 Android 코드는 구현 중이며 실제 결제 검증과 운영 반영은 완료되지 않았다.

## Required Follow-up

- 국가별 상품 저장, 약관 게시와 지원 언어 검토, 실제 Play 테스트 결제·갱신·취소·환불을 마친 후 판매를 연다.
- 판매 중단과 기존 구독 처리 중단을 구분하며 거래가 있는 표를 되돌려 지우지 않는다.
