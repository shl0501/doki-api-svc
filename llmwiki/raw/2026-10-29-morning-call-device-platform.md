---
schema_version: "llmwiki-1.0"
id: "RAW-MORNING-CALL-DEVICE-PLATFORM-20261029-001"
type: "raw"
title: "Morning Call Eligibility per Device Platform"
description: "Decision to judge morning-call eligibility per device platform in the worker, with the account's adult-confirmation country, and to tell each device whether it can receive a schedule"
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
  - "morning-call"
  - "content-access"
related_docs:
  - "../domains/morning-call.md"
  - "../domains/content-access.md"
verification: "corroborated"
created_at: "2026-10-29"
updated_at: "2026-10-29"
ingested_into:
  - "../domains/morning-call.md"
  - "../domains/content-access.md"
---
# Morning Call Eligibility per Device Platform

이 문서는 2026-10-29 api-svc 구조 점검 F24(모닝콜) 회차에서 나온 결정의 원문 근거다.

## Raw Input

- 문제: 모닝콜 자격 판정이 성인 캐릭터를 요청의 플랫폼(`X-Client-Platform`)으로 가른다. 저장 요청에서는 안드로이드
  성인 허용으로 통과하지만, 워커(회차 만들기·발송)에는 요청 문맥이 없어 같은 판정이 늘 거절하고 회차를 말없이
  취소한다. 같은 예약을 iOS 앱은 목록으로 받아 기기 알람(AlarmKit)으로 걸어, iPhone 에서 성인 캐릭터 알람이 울리고
  받기는 403 이다.
- 결정(사용자): 성인 캐릭터 모닝콜도 울린다. 플랫폼은 기기 단위로 본다. 국가는 계정 단위로 본다(성인 확인을 받은 나라).
- 결정(사용자): 자격 판정은 한 함수로 두고 길마다 그 길의 받는 쪽으로 부른다(판정을 둘로 쪼개지 않는다).
- 결정(사용자): 목록에 「이 기기로 울릴 수 있는가」를 싣고, iOS 는 그것이 false 인 예약에 기기 알람을 걸지 않는다.
- 결정(사용자): 모든 판정 함수가 받는 쪽을 필수 인자로 받게 바꾸는 일은 api-svc 구조 개선 단계에서 한다. 이번에는
  모닝콜 길의 판정(`content_access` 성인 접근, `availability.call_allowed`)에 선택 인자로만 더한다.
- 함께 맞춘 것: 모닝콜의 통화 허용을 일반 통화와 같은 `call_allowed` 로 한다(전에는 `call_enabled` 만 봐서
  스위치 켜진 안드로이드에서 일반 통화는 되고 모닝콜 저장은 409 였다).

## Synthesis Status

[Morning Call Domain](../domains/morning-call.md) Invariants 와 [Content Access](../domains/content-access.md) Android Switch 절에 반영했다.
