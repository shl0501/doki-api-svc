---
schema_version: "llmwiki-1.0"
id: "DOMAIN-CONTENT-ACCESS-001"
type: "domain"
title: "Content Access Domain"
description: "Binary ALL or ADULT character audience ratings and verified-member enforcement across discovery, delivery, conversation, and purchase"
status: "draft"
owners:
  - "TBD"
tags:
  - "content-access"
  - "identity"
  - "authorization"
applies_to:
  - "app/services/content_access.py"
  - "app/models/character/character.py"
  - "app/api/routes/characters.py"
  - "app/api/routes/shorts.py"
  - "app/api/routes/gallery.py"
  - "app/api/routes/conversations.py"
  - "app/api/routes/products.py"
source_refs:
  - kind: "raw"
    path: "llmwiki/raw/2026-09-21-binary-content-audience.md"
related_docs:
  - "auth-domain.md"
  - "credit-commerce.md"
  - "../decisions/ADR-0021-portone-payment-integration.md"
verification: "corroborated"
created_at: "2026-09-21"
updated_at: "2026-09-23"
review_after: "2027-03-21"
---
# Content Access Domain

## Sources Of Truth

- 회원의 검증된 생년월일: `member_identity.birth_date`.
- 콘텐츠 이용 등급: `character.audience_rating`의 `ALL` 또는 `ADULT`.
- 유료 콘텐츠 소유 권한: `member_shorts_entitlement`.
- 캐릭터 설정 나이: `character.age`이며 표시·페르소나 전용이다. 접근 판정 근거가 아니다.

## Rating Inheritance

캐릭터가 등급의 정본이고 프로필·쇼츠·갤러리·사진·클립·채팅·통화·연결 상품이 같은
등급을 상속한다. 운영자는 캐릭터 한 곳만 분류한다. 기존 공개 콘텐츠는 migration 084에서
`ALL`로 보존하며, 백오피스가 `ADULT`로 바꾸는 순간 모든 진입점에 같은 정책이 적용된다.

## Viewer Policy

| 회원 상태 | `ALL` | `ADULT` |
|---|---|---|
| 익명 | 허용 | 목록 제외, 직접 접근 거절 |
| 로그인·미인증 | 허용 | 목록 제외, `IDENTITY_VERIFICATION_REQUIRED` |
| 인증된 미성년 | 허용 | 목록 제외, `ADULT_REQUIRED` |
| 인증된 성인 | 허용 | 허용 |

성인 판정은 `services.identity.is_adult`의 연 나이 규칙을 재사용한다. 생년월일이 없거나 인증
시각이 없으면 fail closed로 처리한다.

## Enforcement Boundary

- 목록·검색·탐색·쇼츠·팔로잉·좋아요·대화 목록은 허용되지 않은 `ADULT` 캐릭터를 쿼리에서 제외한다.
- 프로필·갤러리·미디어·좋아요·채팅·스트림·통화는 직접 ID 또는 handle 호출도 403으로 거절한다.
- 상품에 연결된 쇼츠 중 하나라도 `ADULT` 캐릭터 것이면 구매 전에 같은 성인 검사를 한다.
- 연령 자격과 구매 권한은 별개다. 성인이어도 유료 권한이 없으면 원본 URL을 받지 못하고,
  구매 권한이 있어도 성인 자격이 없으면 접근하지 못한다.

## Known Limitation

현재 CDN URL은 URL 보유자에게 공개된다. API는 허용되지 않은 회원에게 URL을 새로 주지 않지만,
이미 유출된 URL을 회수하지는 못한다. 강한 미디어 접근 통제가 필요해지면 ADR-0007의 재검토
조건에 따라 private behavior와 짧은 signed URL 또는 인증 프록시를 도입한다.

`character_clip.audience_rating`과 레거시 `character_action.audience_rating`은 특별행동 영상별
검수·표시값이다. 현재 런타임 접근 판정은 이 값을 읽지 않고 여전히 캐릭터의 등급을 상속한다.
영상별 차단을 도입하기 전에 목록 숨김·직접 접근·통화 중 재생의 모든 경계를 함께 정의해야 한다.
