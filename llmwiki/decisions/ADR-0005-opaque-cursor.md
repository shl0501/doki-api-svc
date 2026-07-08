---
schema_version: "llmwiki-1.0"
id: "ADR-0005"
type: "decision"
title: "Opaque Cursor Pagination — Base64(JSON) in services/common"
description: "List endpoints paginate with a Base64(JSON) opaque cursor shared from app/services/common/cursor.py; clients treat it as an opaque string"
status: "current"
owners:
  - "TBD"
tags:
  - "pagination"
  - "cursor"
  - "api-contract"
applies_to:
  - "app/services/common/cursor.py"
  - "app/api/routes/characters.py"
  - "app/api/routes/shorts.py"
  - "app/api/routes/gallery.py"
  - "app/api/routes/conversations.py"
source_refs:
  - kind: "human"
    ref: "2026-06-24 게시글 조회 API 브레인스토밍 — cursor 방식 결정 (backend2로 이관·확장)"
related_docs:
  - "ADR-0006-pragmatic-layered.md"
verification: "corroborated"
created_at: "2026-07-09"
updated_at: "2026-07-09"
review_after: "2027-01-09"
---
# Context

목록 API(캐릭터·쇼츠·갤러리·대화 메시지)는 무한 스크롤을 지원한다. 구 백엔드에서 결정한 opaque cursor 방식을 backend2로 이관하면서, 커서 모듈을 post 도메인에서 `app/services/common/`으로 옮겨 여러 목록이 공유하게 했다.

# Problem

iOS 클라이언트와의 계약을 안정적으로 유지하면서, 서버가 정렬 기준을 바꿔도 앱 업데이트 없이 동작하는 페이지네이션이 필요하다.

# Decision Constraints

- iOS 앱은 App Store 배포 주기로 업데이트가 느리다.
- 서버 정렬 기준이 나중에 바뀔 수 있다.
- BigInt `id`를 URL에 직접 노출하면 레코드 수를 역산할 수 있다.

# Decision

커서 페이로드를 `JSON → Base64`로 인코딩해 불투명 문자열로 전달한다(`app/services/common/cursor.py`의 `encode_cursor`/`decode_cursor`). 현재 페이로드는 `{"id": ...}`이며 keyset 방식으로 `id` 기준 정렬·필터한다. 클라이언트는 `next_cursor`를 파싱하지 않고 다음 요청에 그대로 전달한다. 디코딩 실패는 `400`.

# Decision Rationale

- 서버가 커서 내부 구조를 자유롭게 바꿔도(정렬 기준 추가 등) iOS는 불투명 문자열만 왕복하므로 앱 업데이트가 필요 없다.
- `id` keyset은 단조 증가라 동시 삽입에도 페이지 경계가 흔들리지 않는다.
- 커서 모듈을 `common`에 두어 모든 목록이 동일 규약(`{"id": ...}`)을 공유한다.

# Alternatives Considered

- Offset/Limit(`?page=2&size=20`).
- 정수 id 직접 노출(`?after=12345`).

# Why Alternatives Are Not Selected Now

offset은 실시간 삽입 시 중복/누락이 생긴다. id 직접 노출은 정렬 기준 변경 시 앱 업데이트가 필요하고 id가 노출된다.

# Evidence

- `app/services/common/cursor.py`가 인코딩/디코딩을 구현한다.
- 캐릭터·쇼츠·갤러리·대화 목록이 이를 공유한다.

# Accepted Downsides And Technical Debt

- Base64는 암호화가 아니다. 커서에 민감 데이터를 넣지 않는다. 커서 위조는 가능하나 쿼리 결과가 비면 자연히 빈 목록이 된다.
- 대화 메시지 목록은 정렬이 `created_at`인데 커서 keyset은 `id`다. 방 안에서 id와 created_at이 단조 일치해 현재는 안전하지만, 그 가정에 의존한다.

# Must Preserve

- `next_cursor`는 항상 불투명 문자열이다. 형식을 클라이언트에 문서화하지 않는다.
- 커서 페이로드에 PII나 비즈니스 민감 데이터를 넣지 않는다.
- 디코딩 실패 시 `400`.

# Reconsider When

- 커서 위조 방지가 실제 보안 요구가 될 때(HMAC 서명 검토).
- 특정 페이지 직접 이동이 필요할 때(offset 병행 검토).

# Related Code And Documents

- `app/services/common/cursor.py`
- [ADR-0006 Pragmatic Layered](ADR-0006-pragmatic-layered.md)

# Open Questions

없음.
