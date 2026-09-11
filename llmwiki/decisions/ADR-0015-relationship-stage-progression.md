---
schema_version: "llmwiki-1.0"
id: "ADR-0015"
type: "decision"
title: "Relationship Stage Progression per Member and Character"
description: "Track how far a member has advanced with a character on member_character.stage, advance it by clearing call missions, and make stage 3 (girlfriend) the gate for text chat"
status: "superseded"
superseded_by: "ADR-0020-conversation-progression-ownership.md"
owners:
  - "TBD"
tags:
  - "schema"
  - "relationship"
  - "chat"
  - "call"
  - "gating"
  - "migration"
applies_to:
  - "app/models/member/member_character.py"
  - "app/models/chatting/video_chatting.py"
  - "app/services/character_chat/service.py"
  - "app/api/routes/conversations.py"
  - "app/api/schemas/character.py"
source_refs:
  - kind: "human"
    ref: "사용자 요청 — 사용자가 이 캐릭터의 어느 스테이지까지 깼는지 백엔드가 알게 하고, 3단계를 다 깨면 여자친구가 된다"
  - kind: "human"
    ref: "iOS(dokilabs-ios-2) Models/RelationshipStage.swift·Models/CallMission.swift — 3단계 관계와 통화 미션이 앱 안에 하드코딩된 상태(백엔드 저장소 밖이라 경로 참조 불가)"
related_docs:
  - "ADR-0020-conversation-progression-ownership.md"
  - "ADR-0003-erd-v2-restructure.md"
  - "ADR-0008-character-chat-port.md"
  - "../contracts/CONTRACT-0001-conversation-send-message.md"
verification: "corroborated"
created_at: "2026-08-03"
updated_at: "2026-09-05"
review_after: "2027-02-03"
---
# Context

> ⚠️ **이 문서는 ADR-0020으로 대체됐다(2026-09-05).** 소유권 원칙 — 회원×캐릭터의 진행 정도를
> api-svc가 갖는다 — 은 살아 있지만, 그것을 떠받치던 **메커니즘은 전부 폐기됐다.**
>
> | | 본 문서(ADR-0015) | 현재(ADR-0020) |
> |---|---|---|
> | 진행을 올리는 것 | 통화 미션 클리어(`video_chatting.mission_cleared`) | chat-svc 챕터 run의 `settlement` 판정 |
> | 단계 축 | `member_character.stage` 0..3 | 통과한 챕터·해금이 제품 어휘의 정본, `stage`는 표시용 파생 |
> | 채팅 게이트 | `stage < 3`이면 403 | 게이트 아님 — 콘텐츠 정본(chat-svc catalog)의 편성 가능 여부 |
> | 판정자 | api-svc가 통화 종료 시 직접 | chat-svc가 run 결과로 판정, api-svc가 보관 |
>
> §2의 통화 미션 판정과 §4의 `stage < 3` 403 게이트는 **구현된 적이 없다.** 현재 `stage`를 읽는
> 곳은 전부 뱃지·클립 세트 선택·말투 밴드 같은 표시용이고 어떤 게이트도 이 값을 읽지 않는다.
> §5의 말투 밴드 매핑만 여전히 유효하다.

앱은 캐릭터와의 관계를 3단계로 올린다. 통화 한 판이 미션 하나이고, 미션을 깨면 단계가 오른다. 3단계를 다 오르면 여자친구가 되고 그때 **텍스트 채팅이 열린다**. 통화가 관계를 올리는 유일한 수단이다.

지금 이 진행 상태는 **백엔드에 존재하지 않는다**. iOS가 캐릭터 id로 하드코딩한 임시값을 쓴다.

```swift
// RelationshipStage.swift — 서버가 stage를 안 내려줘서 쓰는 임시값
static func index(for characterID: String) -> Int? {
    switch characterID {
    case "3": return 3   // 유이 — 여자친구
    case "2": return 2   // 이서연 — 썸타는 중
    default: return nil
    }
}
```

사용자마다 다른 값이어야 하는데 캐릭터별 상수라, 모든 사용자가 같은 화면을 본다.

# Problem

세 가지를 풀어야 한다.

1. **어디에 저장하는가** — (member, character)마다 "어디까지 깼는지"를 남길 자리가 없다.
2. **무엇이 단계를 올리는가** — 통화 종료를 미션 성공으로 볼 기준이 없다. `video_chatting.status`는 `requested|active|ended|declined`뿐이고 성패 개념이 없다.
3. **누가 막는가** — 채팅 진입 제한이 지금 **클라이언트에만** 있다. `POST /api/v1/conversations/{ref}/messages`는 인증만 통과하면 단계와 무관하게 동작한다. 버튼을 숨겨도 API는 열려 있다.

# Decision Constraints

- 매 채팅 턴이 stage를 읽는다(말투 밴드 결정). 읽기가 추가 쿼리 없이 끝나야 한다.
- `member_character`는 이미 (member, character) 조인 표이고 `_get_or_create_room`이 채팅 턴마다 이미 적재한다.
- 진행은 되돌아가지 않는다(단조 증가). 내려가는 규칙이 생기면 이 ADR을 다시 연다.
- 단계 이름·미션 문구는 제품 카피라 서버가 소유하지 않는다. 서버는 **번호만** 소유한다.

# Decision

## 1. 저장 — `member_character`에 컬럼 두 개

새 표를 만들지 않는다.

```
member_character
  + stage             SMALLINT     NOT NULL DEFAULT 0   -- 0=시작 전, 1..3
  + stage_updated_at  TIMESTAMPTZ  NULL
  + UNIQUE (member_id, character_id)                    -- 지금 없다(아래 참조)
```

- `stage`는 **깬 단계 수**다. `0`은 아직 첫 미션도 안 깬 상태이고, iOS의 `nil`(첫 대화 전)에 대응한다.
- `RelationshipStage.girlfriend = 3` — `stage >= 3`이면 여자친구다. 상한은 3이고 넘기지 않는다.
- 단계 이름(`알아가는 중`·`썸타는 중`·`여자친구`)은 클라이언트가 번호로 고른다. 서버는 문자열을 내려보내지 않는다.

`(member_id, character_id)` UNIQUE 제약이 **지금 없다**. 현재 데이터는 14행 전부 중복이 없지만, `_get_or_create_room`이 조회 후 생성이라 동시 요청이면 중복 행이 생길 수 있다. stage가 붙으면 중복 행은 곧 "진행 상태가 두 벌"이라 훨씬 위험해진다. 이 마이그레이션에서 같이 건다.

## 2. 진행 — 통화 종료 시 서버가 판정한다

`video_chatting`에 결과를 남기고, 성공이면 그 자리에서 stage를 올린다.

```
video_chatting
  + mission_stage    SMALLINT  NULL   -- 이 통화가 도전한 단계(시작 시점 stage + 1)
  + mission_cleared  BOOLEAN   NULL   -- 종료 시 판정 결과
```

- 통화 시작(`POST /conversations/{id}/calls`) 시 `mission_stage = member_character.stage + 1`을 박아 둔다. 도중에 stage가 바뀌어도 이 통화가 무엇에 도전했는지가 남는다.
- 통화 종료(`POST /calls/{id}/end`) 시 판정한다. 성공이면 `mission_cleared=true`, `member_character.stage = max(stage, mission_stage)`, `stage_updated_at = now()`.
- **판정 기준은 이 ADR이 정하지 않는다.** 최소 통화 시간처럼 단순한 규칙으로 시작하되, 그 규칙은 별도 결정으로 남긴다(아래 Open Questions).
- 진행은 `member_character` 한 행의 갱신이라 멱등하다. 같은 통화를 두 번 종료해도 `max()` 때문에 두 단계 오르지 않는다.

`stage`가 권위 있는 현재값이고, `video_chatting` 행들이 그 이력이다. 별도 이력 표를 만들지 않는다 — 통화가 미션이므로 통화 로그가 곧 미션 로그다.

## 3. 노출 — 프로필 응답에 `stage`

```
GET /api/v1/characters/{id}   →  CharacterProfileResponse
  + stage: int      # 0..3. 비로그인이면 0.
```

`RelationshipStage.index(for:)`가 이 값을 그대로 읽으면 iOS의 하드코딩 `switch`가 사라진다. 주석이 예고한 교체 지점이 정확히 이 함수다.

캐릭터 목록·대화 목록에도 같은 필드를 더한다 — 목록에서 관계 뱃지를 그리려면 필요하다.

## 4. 게이트 — 서버가 막는다

`POST /api/v1/conversations/{character_ref}/messages`가 `stage < 3`이면 **403**을 반환한다.

```json
{"detail": "아직 이 캐릭터와 채팅할 수 없습니다.", "required_stage": 3, "current_stage": 1}
```

클라이언트는 버튼을 계속 숨기되, 서버가 최종 판정자다. 지금처럼 클라이언트만 막으면 API를 직접 부르는 것으로 우회된다 — 채팅이 유료 사진 발송 경로이기도 해서(CONTRACT-0001 `photo`) 우회 비용이 실제 매출로 이어진다.

## 5. 말투 — `_RELATIONSHIP_BAND` 하드코딩 제거

```python
# app/services/character_chat/service.py:48 — 현재
_RELATIONSHIP_BAND = "early"
```

이 값이 `renderer`로 넘어가 `spec.relationship_policy[band]`로 말투를 고른다. 페르소나에는 `early`·`established`·`intimate` 세 밴드가 다 정의돼 있는데 채팅은 **항상 `early`로 렌더링된다**. 여자친구만 들어올 수 있는 채팅에서 캐릭터가 방금 만난 사람처럼 말한다.

stage로 밴드를 고른다:

| stage | band | 의미 |
|---|---|---|
| 0–1 | `early` | 알아가는 중 |
| 2 | `established` | 썸타는 중 |
| 3 | `intimate` | 여자친구 |

게이트(4)가 서면 채팅은 stage 3만 들어오므로 실질적으로 `intimate` 고정이 된다. 그래도 매핑을 두는 이유는 게이트를 낮추거나 미리보기를 열 때 말투가 자동으로 따라오게 하기 위해서다.

# Decision Rationale

- **`member_character`에 얹는 이유**: 채팅 턴이 이미 이 행을 적재한다(`_get_or_create_room`). 별도 표면 턴마다 조인이나 쿼리가 하나 늘고, 그 비용이 모든 메시지에 붙는다.
- **별도 이력 표를 안 만드는 이유**: 통화가 미션이라 `video_chatting`이 이미 이력이다. `mission_stage`·`mission_cleared` 두 컬럼이면 "언제 어느 단계를 깼는가"가 복원된다.
- **서버가 문자열을 안 내려보내는 이유**: `알아가는 중` 같은 카피는 제품이 자주 바꾼다. 번호만 계약에 두면 카피 변경에 서버 배포가 필요 없다.
- **`max()`로 갱신하는 이유**: 통화 종료가 재시도·중복 호출될 수 있다. 단조 증가 + `max`면 중복이 무해하다.

# Alternatives Considered

- 전용 표 `member_character_stage`(member, character, stage, updated_at) 신설.
- 미션 클리어를 행으로 쌓는 이벤트 소싱 `member_mission_clear`, 현재 stage는 집계로 계산.
- stage를 저장하지 않고 매번 통화 이력에서 계산.
- 게이트를 클라이언트에만 두고 서버는 열어 두기(현재 상태 유지).

# Why Alternatives Are Not Selected Now

전용 표는 `member_character`와 1:1이라 조인만 늘린다. 이벤트 소싱은 미션 종류가 늘고 되돌리기·보정이 생길 때 가치가 있는데, 지금은 단조 증가 3단계라 집계 비용만 든다. 매번 계산하는 방식은 채팅 턴마다 통화 이력을 훑게 되어 가장 뜨거운 경로를 느리게 한다. 클라이언트 전용 게이트는 유료 사진 경로가 그대로 노출되어 지금 상태로 두기 어렵다.

# Accepted Downsides And Technical Debt

- 미션 성공 판정 규칙이 비어 있다. 규칙이 정해질 때까지 stage는 관리자 조작이나 시드로만 오른다.
- `stage`가 `member_character`에 있어 관계 관련 컬럼이 앞으로 더 붙으면 이 표가 비대해진다. 3개를 넘어가면 전용 표로 분리한다.
- iOS의 `CallMission` 문구가 앱 안에 고정돼 있다. 서버가 미션을 내려주는 것은 이 ADR 범위 밖이다.

# Must Preserve

- `stage`는 단조 증가한다. 낮추는 경로를 만들지 않는다.
- `stage` 상한은 3이다. `RelationshipStage.girlfriend`와 같은 값을 유지한다.
- `(member_id, character_id)` UNIQUE — 진행 상태가 두 벌이 되면 안 된다.
- 채팅 게이트는 서버가 최종 판정자다. 클라이언트 숨김은 UX일 뿐이다.

# Reconsider When

- 미션이 통화 외의 수단(선물·출석·이벤트)으로도 깨질 때 — `video_chatting`이 더 이상 미션 이력이 아니게 된다.
- 관계가 내려갈 수 있게 될 때(방치 시 하락 등) — 단조 증가 가정이 깨진다.
- 캐릭터마다 단계 수가 달라질 때 — 상한 3이 캐릭터별 값이 된다.

# Related Code And Documents

- `app/models/member/member_character.py`, `app/models/chatting/video_chatting.py`
- `app/services/character_chat/service.py`(`_RELATIONSHIP_BAND`), `app/services/character_chat/persona/renderer.py`
- `app/api/routes/conversations.py`, `app/api/schemas/character.py`
- iOS: `Models/RelationshipStage.swift`, `Models/CallMission.swift`, `Components/GirlfriendPerksSheet.swift`
- [ADR-0003 ERD v2](ADR-0003-erd-v2-restructure.md), [CONTRACT-0001](../contracts/CONTRACT-0001-conversation-send-message.md)

# Open Questions

- **미션 성공 판정 기준**: 최소 통화 시간인가, 대화 턴 수인가, LLM 판정인가. 이 ADR은 저장 자리(`mission_cleared`)만 정하고 규칙은 비워 둔다. 규칙이 정해지면 별도 ADR로 남긴다.
- **유료 사진과 관계 보상의 충돌**: `GirlfriendPerksSheet`는 "여자친구에게만 보여주는 모습이 열려요"라고 약속하는데, 채팅 안의 사진은 `access_tier='paid'`로 다시 크레딧을 요구한다(30크레딧). 관계로 한 번 치른 값에 또 청구하는 구조라 약속과 어긋나 보인다. 여자친구 도달 시 일부 사진을 자동 해금할지 결정이 필요하다.
- **비로그인 처리**: 프로필 응답의 `stage`를 0으로 줄지 `null`로 줄지. iOS는 `nil`을 "첫 대화 전"으로 쓰므로 `null`이 더 가까울 수 있다.
