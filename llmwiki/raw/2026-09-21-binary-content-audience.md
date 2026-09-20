---
schema_version: "llmwiki-1.0"
id: "RAW-BINARY-CONTENT-AUDIENCE-20260921-001"
type: "raw"
title: "Binary content audience and verified-adult access"
description: "User decision to classify character content as ALL or ADULT and vary discovery, access, and purchase by verified member age"
status: "archived"
source_layer: "raw"
event_type: "decision"
sensitivity: "normal"
synthesis_status: "ingested"
owners:
  - "TBD"
tags:
  - "content-access"
  - "identity"
  - "audience-rating"
related_docs:
  - "../domains/content-access.md"
verification: "corroborated"
created_at: "2026-09-21"
updated_at: "2026-09-21"
ingested_into:
  - "../domains/content-access.md"
---
# Binary content audience and verified-adult access

## Raw Input

본인인증의 목적은 회원마다 접근·결제·노출 콘텐츠를 다르게 하는 것이다. 콘텐츠 등급은
복잡한 연령 단계 없이 전체 이용가와 성인용 두 종류만 둔다.

## Agent Notes

- 통신사가 확인한 `member_identity.birth_date`로 성인 여부를 계산한다.
- 캐릭터의 설정 나이 문자열은 접근 판정에 쓰지 않는다.
- 캐릭터에 `ALL` 또는 `ADULT`를 지정하고 하위 프로필·쇼츠·갤러리·채팅·통화·상품이 상속한다.
- 성인용 목록은 익명·미인증·미성년 회원에게 노출하지 않고, 직접 접근은 원인을 구분해 거절한다.
- 유료 구매 권한은 연령 자격과 별도이며 두 조건을 모두 만족해야 한다.

## Required Follow-up

- 운영자가 백오피스에서 실제 성인 캐릭터를 `ADULT`로 분류한다.
- 공개 CDN URL 유출이 실질 위험이 되면 signed URL 또는 인증 프록시를 도입한다.
