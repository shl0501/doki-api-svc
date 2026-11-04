---
schema_version: "llmwiki-1.0"
id: "ADR-0005"
type: "decision"
title: "Opaque Cursor Pagination — Base64(JSON) in services/common"
description: "List endpoints paginate with a Base64(JSON) opaque cursor shared from app/services/common/cursor.py; clients treat it as an opaque string"
status: "draft"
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
updated_at: "2026-11-04"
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

커서 페이로드를 `JSON → Base64`로 인코딩해 불투명 문자열로 전달한다(`app/services/common/cursor.py`의 `encode_cursor`/`decode_cursor`). 클라이언트는 `next_cursor`를 파싱하지 않고 다음 요청에 그대로 전달한다. 디코딩 실패는 `400`이다.

대화 메시지는 논리 시각 `coalesce(occurred_at, created_at)`과 `id`를 함께 사용한다. 페이로드는 `{"occurred_at": ..., "id": ...}`이며 두 값이 가리키는 행이 현재 회원·캐릭터의 방에 실제로 존재하고 논리 시각도 일치해야 한다. 페이지는 이 두 값보다 작은 행을 내림차순으로 `limit + 1`개 고른 뒤 lookahead를 제외하고 화면용 오름차순으로 반환한다. 따라서 늦게 저장된 opening이나 같은 시각의 행도 이전 페이지와 안정적으로 구분한다.

# Decision Rationale

- 서버가 커서 내부 구조를 자유롭게 바꿔도(정렬 기준 추가 등) iOS는 불투명 문자열만 왕복하므로 앱 업데이트가 필요 없다.
- 각 목록이 실제 정렬 기준을 커서에 함께 넣으므로 동시 삽입이나 지연 저장이 있어도 이미 확정한 페이지 경계를 다시 해석하지 않는다.
- 커서 모듈을 `common`에 두되, 각 서비스가 자신의 정렬 tuple과 소유 범위를 검증한다.

# Alternatives Considered

- Offset/Limit(`?page=2&size=20`).
- 정수 id 직접 노출(`?after=12345`).

# Why Alternatives Are Not Selected Now

offset은 실시간 삽입 시 중복/누락이 생긴다. id 직접 노출은 정렬 기준 변경 시 앱 업데이트가 필요하고 id가 노출된다.

# Evidence

- `app/services/common/cursor.py`가 인코딩/디코딩을 구현한다.
- 캐릭터·쇼츠·갤러리·대화 목록이 이를 공유한다.

# Accepted Downsides And Technical Debt

- Base64는 암호화가 아니다. 커서에 민감 데이터를 넣지 않는다. 디코딩된 값은 각 서비스가 자신의 정렬 기준과 소유 범위 안에서 검증한다.
- Base64 페이로드 자체는 위조할 수 있으므로 서비스가 커서 행의 방 소유권과 논리 시각을 매 요청 검증한다.

# Must Preserve

- `next_cursor`는 항상 불투명 문자열이다. 형식을 클라이언트에 문서화하지 않는다.
- 커서 페이로드에 PII나 비즈니스 민감 데이터를 넣지 않는다.
- 디코딩 실패 시 `400`.
- 대화 메시지 커서의 `occurred_at`과 `id` 중 하나만 신뢰하지 않고, 현재 방의 행과 두 값을 함께 대조한다.

# Reconsider When

- 커서 위조 방지가 실제 보안 요구가 될 때(HMAC 서명 검토).
- 특정 페이지 직접 이동이 필요할 때(offset 병행 검토).

# Related Code And Documents

- `app/services/common/cursor.py`
- [ADR-0006 Pragmatic Layered](ADR-0006-pragmatic-layered.md)

# Open Questions

없음.

# Amendments

## 2026-11-04 — 늘어나는 목록은 전부 이 커서, 해독 함수가 꼴까지 검사 (draft, X18·X7)

[ADR-0035](ADR-0035-api-svc-layering-and-usecase-rules.md) X18·X7 의 방향이다. 해당 축 PR 이 코드와 함께 반영할 때까지 목표 규칙이며, 그 전까지는 위 본문이 지금 동작이다.

- 범위(Context·Evidence 의 네 목록): 행이 늘어나는 목록은 이 커서로 나눈다(네 목록 밖 포함, 쇼츠 순번 커서도). 크기가 정해진 묶음(설정·매니페스트·순위표 상위 N)은 한 덩어리로 낸다. 앱이 커서를 보낸다.
- 해독(Decision·Rationale·Accepted Downsides·Must Preserve 의 「디코딩 실패는 400」): 커서는 공용 해독 함수 하나가 기대 키·타입까지 검사해 업무 예외 400 을 낸다.
