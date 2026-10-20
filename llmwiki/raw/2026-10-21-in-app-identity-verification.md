---
schema_version: "llmwiki-1.0"
id: "RAW-IN-APP-IDENTITY-20261021-001"
type: "raw"
title: "In-app KCP Identity Verification"
description: "Product owner directive that tapping identity verification in the app must open the real KCP phone verification inside the app, not the external browser and not a consent-only step"
status: "archived"
source_layer: "raw"
event_type: "intent"
sensitivity: "normal"
synthesis_status: "ingested"
owners:
  - "TBD"
tags:
  - "llmwiki"
  - "raw"
  - "identity"
  - "portone"
related_docs:
  - "../decisions/ADR-0021-portone-payment-integration.md"
verification: "corroborated"
created_at: "2026-10-21"
updated_at: "2026-10-21"
ingested_into:
  - "../decisions/ADR-0021-portone-payment-integration.md"
---
# In-app KCP Identity Verification

이 문서는 2026-10-21 대표 지시(앱 안 본인인증)의 원문 근거다.

## Raw Input

대표: "본인인증이 그거 동의 누르는 게 아니지. 그거는 회원가입할 때 뜨는 거고, 본인인증은 그 KCP 본인인증 그거 써야지", "본인인증이 왜 웹으로 열려".

- 앱에서 본인인증을 누르면 앱 안에서 실제 KCP 휴대폰 본인인증(포트원 V2, 서버에 설정된 채널)이 떠야 한다.
- 외부 브라우저로 나가지 않는다. "동의 = 인증" 같은 가짜 단계도 두지 않는다. 회원가입 동의 화면은 그대로 둔다.

## Agent Notes

- 그때까지 iOS·Android 는 본인인증 버튼이 외부 브라우저로 웹 `/identity-verification` 을 열었다. 브라우저에는 앱 토큰이 없어
  다시 로그인해야 했고, 로그인된 경우에도 첫 화면은 개인정보 수집·이용 동의 체크와 버튼이었다 — 대표가 본 "동의 누르는 거"다.
- 포트원 본인인증창은 브라우저 SDK 로만 뜨므로, 서버가 앱 WebView 용 페이지(`GET /api/v1/identity/app-verify`)를 내리고
  앱이 동의 기록·결과 확정을 자기 토큰으로 한다. 페이지는 토큰을 받지 않는다.
- 동의(`identity_privacy_consent`)는 인증창 직전의 필수 체크 하나로 남긴다. 법적으로 수집 전에 받아야 하고, 인증으로 치지 않는다.
- 반영: [ADR-0021](../decisions/ADR-0021-portone-payment-integration.md).
