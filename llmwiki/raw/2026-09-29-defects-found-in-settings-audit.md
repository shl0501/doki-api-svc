---
schema_version: "llmwiki-1.0"
id: "RAW-SETTINGS-AUDIT-DEFECTS-20260929-001"
type: "raw"
title: "Defects found during the settings audit and which ones the user chose to fix"
description: "Paid photo unlock never charged credits, FCM 400 responses deleted valid push tokens, the consent route raised on leap day, and the replay route ignoring the stream switch turned out to be intended"
status: "archived"
source_layer: "raw"
event_type: "root_cause"
sensitivity: "normal"
synthesis_status: "ingested"
owners:
  - "TBD"
tags:
  - "credit"
  - "push"
  - "member"
related_docs:
  - "../domains/credit-commerce.md"
  - "../contracts/CONTRACT-0001-conversation-send-message.md"
verification: "corroborated"
created_at: "2026-09-29"
updated_at: "2026-09-29"
ingested_into:
  - "../domains/credit-commerce.md"
  - "../contracts/CONTRACT-0001-conversation-send-message.md"
---
# Defects found during the settings audit and which ones the user chose to fix

이 문서는 2026-09-29 하드코딩 설정값 전수조사 중에 나온 결함과, 사용자가 고치기로 고른 것의 원문 근거다.

## Raw Input

사용자가 고치라고 고른 것은 셋이다.

- **유료 사진 해금이 크레딧을 빼지 않았다.** `POST /characters/{id}/photos/{photo_id}/unlock` 은 해금 기록만 남겼고, 코드에 차감을 나중에 붙이라는 메모가 있었다. 응답의 `spent_credit` 은 뺀 것처럼 가격을 돌려줬다. 사용자는 특별행동 구매와 같은 얼개로 구현하라고 했다.
- **FCM 의 400 응답을 죽은 토큰으로 보고 지웠다.** 발송기는 상태 코드 400·403·404 를 전부 삭제 대상으로 봤다. 400 은 우리가 보낸 메시지가 틀렸을 때도 나온다.
- **동의 경로의 가입 연령 계산이 2월 29일에 예외를 냈다.** 가입 경로에는 보정이 있었고 동의 경로에는 없었다. 다음 해당일은 2028-02-29 다.

사용자가 고치라고 골랐지만 **결함이 아니었던 것**이 하나 있다.

- 이벤트 재수신 경로(`GET .../turns/{turn_id}/events`)가 `CHAT_STREAM_ENABLED` 를 확인하지 않는다는 지적이다. 예전 `.env.example` 은 "재수신은 이 스위치와 무관하게 열려 있다"고 적고 있었다. 스위치를 꺼도 이미 시작된 턴은 끝까지 받아야 한다. 의도한 동작이라 고치지 않았다.

사용자가 고치지 않기로 한 것은 다음과 같다.

- 통화 중 사진 계획이 잠긴 사진의 원본 URL 을 내려준다. 코드 주석은 제품 결정이라고 적는다. 사진 목록 경로는 반대로 URL 을 비운다.

## Agent Notes

- `event_type` 은 root_cause 다. 합성 대상은 Credit Commerce Domain 과 CONTRACT-0001 이다.
- 사진 해금 경로를 부르는 클라이언트는 웹·iOS·Android 어디에도 없었다. 그래서 요청 모양을 바꿔도(`Idempotency-Key` 필수, 본문에 `expected_credit_price`) 깨지는 쪽이 없다.
- 인증은 dev 회원 폴백을 받던 것에서 실제 회원만 받도록 바꿨다. 돈이 움직이는 경로다.
- `member_photo_unlock` 에는 멱등 키 컬럼이 없다. 같은 사진의 이중 차감은 `(member_id, character_photo_id)` 유일 제약이 막는다. 같은 키를 다른 사진에 쓰는 것은 크레딧 원장의 키로 찾아 거절한다. 스키마는 바꾸지 않았다.
- FCM 의 `INVALID_ARGUMENT` 는 같은 발송에서 다른 기기가 접수했을 때만 그 토큰을 지운다. 접수된 기기가 하나도 없으면 메시지가 틀렸을 수 있으므로 남긴다. 기기가 하나뿐인 회원의 형식이 틀린 토큰은 이 규칙으로는 지워지지 않는다.
- 연령 상수는 법이 정한 값이라 설정으로 빼지 않고 `app/services/member/age.py` 한 곳에 모았다.

## Required Follow-up

- 앱이 사진 해금을 붙일 때 `Idempotency-Key` 와 `expected_credit_price` 를 보내야 한다.
- 잠긴 사진의 원본 URL 노출은 부채로 남아 있다.
