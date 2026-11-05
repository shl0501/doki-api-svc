---
schema_version: "llmwiki-1.0"
id: "RAW-OFFERWALL-POSTBACK-20261106-001"
type: "raw"
title: "Offerwall Reward Postback"
description: "Provider-agnostic offerwall postback that grants free credits once per transaction, off by default and enabled through app_config"
status: "archived"
source_layer: "raw"
event_type: "decision"
sensitivity: "normal"
synthesis_status: "ingested"
owners:
  - "TBD"
tags:
  - "llmwiki"
  - "raw"
  - "credit"
  - "offerwall"
related_docs:
  - "../domains/credit-commerce.md"
  - "../decisions/ADR-0026-app-settings-store.md"
  - "../decisions/ADR-0035-api-svc-layering-and-usecase-rules.md"
verification: "corroborated"
created_at: "2026-11-06"
updated_at: "2026-11-06"
ingested_into:
  - "../domains/credit-commerce.md"
  - "../decisions/ADR-0026-app-settings-store.md"
  - "../decisions/ADR-0035-api-svc-layering-and-usecase-rules.md"
---
# Offerwall Reward Postback

## Raw Input

- 회원이 외부 오퍼월(핀크럭스·TNK·애드팝콘 같은 국내 네트워크)에서 미션을 마치면 네트워크가 서버 간 포스트백을 보내고, 우리는 거래 하나에 한 번 크레딧을 준다.
- 네트워크 사양은 아직 공개되지 않았고 가입은 나중이다. 그래서 특정 네트워크에 묶지 않고, 기본은 꺼 두며, 코드 변경 없이 설정만으로 켠다.
- 시크릿은 `app_config` 에 두지 않고 환경 설정 `OFFERWALL_SECRET_<PROVIDER>` 로 둔다.
- 웹 화면이 쓸 `GET /api/v1/offerwall/providers` 를 함께 둔다. 공급자 설정의 `title`·`launch_url`(`{user_key}` 자리)로 회원별 주소를 만든다.

## Agent Notes

- 회원 모델에 추측할 수 없는 공개 식별자가 없다. 스토어 결제의 `appAccountToken`·`obfuscatedAccountId` 는 회원 번호의 비밀 없는 해시라 추측할 수 있고 거꾸로 찾을 수도 없다. 그래서 회원 번호를 쓰고 새 칸은 더하지 않았다. 남의 번호로 바꾼 포스트백은 서명에서 막히지만, 번호가 오퍼월 주소에 실려 네트워크에 넘어간다.
- ADR-0035 X10 의 콜백 규칙(영구 실패는 행 + 2xx)과 다르게, 모르는 회원·보상 범위 밖은 「처리 못 한 알림」 행을 남기고 400 을 돌려준다. 오퍼월은 성공 응답을 지급 완료로 읽기 때문이다.
- 서명 공식(값을 이어 붙이고 시크릿을 붙인 md5·sha256, 또는 HMAC-SHA256)은 자리만 잡은 것이다. 네트워크 사양을 받으면 바꾼다.
- 지급은 출석·피드백 보상과 같이 무상 크레딧이고 만료가 없다.

## Required Follow-up

- 네트워크 가입 뒤 사양에 맞춰 서명 공식·파라미터 이름·성공 본문을 고친다.
- 무상 크레딧 만료(없음)가 제품 의도와 맞는지 확인한다.
