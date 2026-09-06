# 새 캐릭터 온보딩

캐릭터 온보딩은 backoffice가 api-svc 공유 원장에 UID를 먼저 발급하고, 그 UID를 chat-svc
콘텐츠에 기록한 뒤 발행된 catalog를 같은 UID로 다시 대조하여 활성화하는 절차다. product
api-svc는 공유 DB 스키마, 읽기 경로와 복원 가능한 seed snapshot을 소유한다. 서비스 간
캐릭터와 챕터 정체성에는 슬러그가 아니라 UID를 사용한다.

## 식별자와 소유권

| 식별자 | 소유자와 용도 | 권위 |
|---|---|---|
| 숫자 `characterId` | api-svc의 `character.id`다. api-svc 내부 FK와 `/api/v1/characters/{characterId}` 같은 공개 제품 경로에서 사용한다. | api-svc 로컬 행을 식별한다. 서비스 간 캐릭터 정체성으로 사용하지 않는다. |
| `characterUid` | backoffice가 api-svc 공유 원장에 발급하고 chat-svc가 Quest, catalog, 플레이스루와 관계 상태에 사용한다. | 캐릭터의 변경 불가능한 정본이다. |
| `chapterUid` | backoffice가 api-svc 공유 원장의 모든 `CHAPTER`와 `FREE_CHAT` slot에 발급하고 chat-svc가 콘텐츠와 run에 사용한다. | 챕터의 변경 불가능한 정본이다. |
| `characterSlug`, `chapterSlug` | chat-svc가 필요할 때 display/alias metadata로 제공한다. | nullable 비권위 메타데이터다. |

앱은 api-svc 공개 API에 숫자 `characterId`나 handle을 사용할 수 있다. api-svc는 이 값으로
로컬 원장 행을 찾은 뒤, chat-svc에는 그 행의 `characterUid`와 선택한 슬롯의
`chapterUid`만 전달한다. 두 데이터베이스 사이에 FK를 만들지 않는다.

> ⚠️ Contradiction: 이 온보딩과 현재 backoffice의 `create_character()`는 backoffice가 모든
> slot UID를 발급한다고 설명하지만, [ADR-0017](../llmwiki/decisions/ADR-0017-conversation-progression-ownership.md)
> §8은 deploy seed가 slot을 만들고 backoffice는 내용만 동기화한다고 설명한다. 이번 정합화는
> 현재 생성 API와 seed snapshot을 모두 유지하며, 별도 소유권 결정 없이 어느 쓰기 경로도
> 제거하지 않는다.

관계 진행의 정본은 api-svc의 `member_character.stage`와 run별
`member_chapter_settlement` 원장이다. chat-svc의 `user_id × characterUid` journey는 run 재개와
전사 carryover 같은 엔진 내부 계산에 남지만 제품 진행의 정본은 아니다. chat-svc는 run 결과를
판정하고 api-svc가 그 settlement를 멱등하게 반영한다. 이 소유권은 ADR-0015를 대체한
[ADR-0017](../llmwiki/decisions/ADR-0017-conversation-progression-ownership.md)을 따른다.

## 사용자 신뢰 경계

앱은 api-svc에 앱 JWT를 보낸다. api-svc는 JWT를 검증하여 `member.id`를 확인하고,
chat-svc로 요청할 때 그 값을 `X-User-Id` 신뢰 헤더에 넣는다. `X-User-Id`는 검증된 회원
ID를 전달하는 헤더이지 토큰이 아니다. 서비스 인증은 별도의 `X-RQC-Internal-Token`이
담당한다.

```text
앱 JWT
  -> api-svc가 JWT를 검증하여 member.id를 확인한다.
  -> api-svc가 X-User-Id, 내부 서비스 토큰, characterUid를 구성한다.
  -> api-svc가 로컬 진행 원장에서 chapterUid와 carryover run을 선택한다.
  -> chat-svc가 세션을 열고 runId와 settlement 판정을 반환한다.
  -> api-svc가 settlement를 로컬 진행 원장에 멱등하게 반영한다.
```

클라이언트가 서비스 간 헤더를 직접 선택하도록 전달하지 않는다. Admin catalog 확인 요청은
사용자 journey가 아니므로 backoffice가 `X-User-Id: admin-catalog-check`를 넣고, 동일하게 내부
서비스 토큰으로 요청을 인증한다.

## 온보딩 절차

### 1. backoffice에서 원장 정체성을 발급한다

Admin에서 캐릭터를 비활성 상태로 생성한다.

```http
POST /api/v1/admin/characters
Authorization: Bearer <admin credential>
Content-Type: application/json

{
  "name": "한소민",
  "handle": "han-somin",
  "isActive": false
}
```

생성 응답의 숫자 `id`는 이후 Admin 작업에 사용한다. backoffice는 `characterUid` 한 개와
1~3번 `CHAPTER`, 4번 `FREE_CHAT`의 `chapterUid` 네 개를 공유 원장에 발급한다. 추가
`FREE_CHAT`은 5번부터 중간 누락 없이 연속 번호로 발급할 수 있다. 다음과 같은 핵심 필드를
따로 기록한다.

```json
{
  "id": 42,
  "characterUid": "b505a441-2f48-4616-9c87-d6a16589d7b5",
  "chapterSlots": [
    {"number": 1, "chapterUid": "495aea8d-fd46-474b-a1b3-62d718020e03", "mode": "CHAPTER", "entryStage": "STRANGER"},
    {"number": 2, "chapterUid": "d9aacf01-1fe1-4ea5-81fb-dbc54607ee50", "mode": "CHAPTER", "entryStage": "ACQUAINTANCE"},
    {"number": 3, "chapterUid": "532c2f5c-c47b-4bb8-9a1f-7d09a5639b4a", "mode": "CHAPTER", "entryStage": "FLIRTING"},
    {"number": 4, "chapterUid": "9b67f44f-8416-4eb3-a54a-bbeb399ac0e9", "mode": "FREE_CHAT", "entryStage": "DATING"}
  ],
  "chatReady": false,
  "chatEnabled": false,
  "isActive": false
}
```

UID를 콘텐츠 저작자가 임의로 새로 만들거나 다른 캐릭터의 UID를 재사용하면 안 된다.

### 2. 원장 UID로 Quest v4를 저작한다

relationship-quest-chat의 `data/`에 페르소나, 관계 프로필, 퀘스트, 세 `CHAPTER`와 하나
이상의 `FREE_CHAT`을 저작한다.
Quest 스키마는 `character-quest-v4`를 사용하고, 1단계에서 받은 UID를 그대로 넣는다.

```json
{
  "schemaVersion": "character-quest-v4",
  "questRevision": "han-somin-quest-v4",
  "characterUid": "b505a441-2f48-4616-9c87-d6a16589d7b5",
  "characterSlug": "han-somin",
  "display": {
    "name": "한소민",
    "tagline": "낯선 만남에서 시작하는 관계",
    "order": 10
  },
  "personaRevision": "han-somin-persona-v1",
  "chapters": [
    {
      "chapterUid": "495aea8d-fd46-474b-a1b3-62d718020e03",
      "chapterSlug": "han-somin-first-meeting-cafe",
      "chapterRevision": "han-somin-chapter-1-v1",
      "profileRevision": "han-somin-chapter-profile-1-v1",
      "mode": "CHAPTER",
      "entryStage": "STRANGER",
      "turnLimit": 15
    },
    {
      "chapterUid": "d9aacf01-1fe1-4ea5-81fb-dbc54607ee50",
      "chapterSlug": null,
      "chapterRevision": "han-somin-chapter-2-v1",
      "profileRevision": "han-somin-chapter-profile-2-v1",
      "mode": "CHAPTER",
      "entryStage": "ACQUAINTANCE",
      "turnLimit": 15
    },
    {
      "chapterUid": "532c2f5c-c47b-4bb8-9a1f-7d09a5639b4a",
      "chapterSlug": "han-somin-confession",
      "chapterRevision": "han-somin-chapter-3-v1",
      "profileRevision": "han-somin-chapter-profile-3-v1",
      "mode": "CHAPTER",
      "entryStage": "FLIRTING",
      "turnLimit": 15
    },
    {
      "chapterUid": "9b67f44f-8416-4eb3-a54a-bbeb399ac0e9",
      "chapterSlug": "han-somin-video-call",
      "chapterRevision": "han-somin-video-call-v1",
      "mode": "FREE_CHAT",
      "entryStage": "DATING",
      "turnLimit": null
    }
  ]
}
```

`characterSlug`와 `chapterSlug`는 생략하거나 `null`로 둘 수 있다. 값이 비어 있거나,
중복되거나, 이후 바뀌어도 발행, 동기화, `chatReady`, 활성화, 조회 순서, 정렬과 검색을
결정하지 않는다. 슬러그를 FK, 소유권 검사, 캐시 키, fallback 조회 또는 서비스 간 필수
입력으로 사용하지 않는다.

배열의 앞 세 항목은 플랫폼 `CHAPTER` 슬롯이고, 네 번째 이후 항목도 플랫폼이 UID를 발급한
`FREE_CHAT` 슬롯이다. `FREE_CHAT`은 번호가 연속되고 `entryStage=DATING`, `turnLimit=null`이며
gate·assessment·final dialogue를 두지 않는다. backoffice는 모든 항목을 원장과 대조하고
`character_chapter`에 동기화한다.

### 3. Quest v4를 발행하고 검증한다

relationship-quest-chat의 `docs/character-authoring/` 가이드에 따라 콘텐츠를 발행하고
검증한다.

```bash
uv run relationship-quest-content publish --data-dir data
uv run relationship-quest-content verify --data-dir data
```

활성 release와 pointer는 Quest v4를 가리켜야 한다. chat-svc의 UID 경로가 같은
`characterUid`, 1~3번 `CHAPTER`와 4번부터 연속된 모든 `FREE_CHAT`의 원장 `chapterUid`를
반환하는지 확인한다.

```http
GET /v1/characters/b505a441-2f48-4616-9c87-d6a16589d7b5
X-User-Id: admin-catalog-check
X-RQC-Internal-Token: <service credential>
```

### 4. UID catalog를 backoffice에서 동기화한다

Admin sync에는 api-svc의 로컬 숫자 `id`를 사용한다.

```http
POST /api/v1/admin/characters/42/chapters/sync
Authorization: Bearer <admin credential>
```

backoffice는 원장의 `characterUid`로 chat-svc의 단건 UID 경로를 한 번 조회한다. 응답의
`characterUid`, 모든 `chapterUid`, 슬롯 번호, mode와 진입 단계를 원장과 대조한 뒤 title,
goal, nullable turn limit, chapter revision, 동기화 시각과 선택적 chapter slug를 한
트랜잭션으로 복사한다. UID가 다르거나 슬롯이 누락·중복되면 전체 변경을 롤백한다.

동기화 응답에서 `characterUid`, `syncedAt`, 전체 행 수인 `synced`와 모든 챕터를 확인한다. 이어서
`GET /api/v1/admin/characters`의 같은 캐릭터에서 `chatReady`가 `true`인지 확인한다.

### 5. 전체 원장의 `chatReady`를 확인한다

`chatReady`는 저장 필드가 아니라 backoffice가 catalog 동기화 완전성을 진단하는 상태다.
제품 api-svc가 채팅을 실제로 열지는 별도 저장 필드 `Character.chat_enabled`만으로 판단하며,
원장 배열의 모양이나 `synced_at`을 runtime gate로 사용하지 않는다. 관리 진단은 다음 조건을
모두 요구한다.

1. 1~3번은 정확히 세 개의 `CHAPTER`이며 stage는 각각 `STRANGER`, `ACQUAINTANCE`,
   `FLIRTING`이고 turn limit은 NULL이 아니어야 한다.
2. 4번부터 하나 이상의 `FREE_CHAT`이 중간 누락 없이 이어지며 모두 `DATING`이고 turn limit은
   NULL이어야 한다.
3. 모든 행에는 동기화된 title, goal, chapter revision과 동기화 시각이 있어야 한다.

이 상태를 만들기 전에 sync gate가 catalog의 `characterUid`와 모든 `chapterUid`를 원장의 UID
집합과 대조하고, 각 UID가 고유하며 같은 번호, mode와 stage의 슬롯에 속하는지 검증한다.

선택적 슬러그의 유무, 중복과 변경은 이 계산에 포함하지 않는다.

### 6. 마지막에 활성화한다

동기화와 `chatReady` 확인이 끝난 뒤, 별도 승인으로 공개 노출과 채팅 제공을 활성화한다.

```http
PATCH /api/v1/admin/characters/42
Authorization: Bearer <admin credential>
Content-Type: application/json

{"isActive": true, "chatEnabled": true}
```

catalog sync는 `isActive`나 `chatEnabled`를 자동 변경하지 않는다. 활성화 요청은 catalog를
다시 한 번 UID로 조회하고 모든 원장 행을 같은 트랜잭션에서 갱신한다. 갱신 결과가
`chatReady`가 아니면 메타데이터 변경과 두 활성 상태를 모두 롤백한다. 따라서 원장 생성 →
UID 기록 → Quest v4 저작·발행 → UID catalog sync → `chatReady` 확인 → 별도 승인된
`isActive`·`chatEnabled` 활성화 순서를 바꾸지 않는다. 통화 제공은 `call_enabled`의 독립
수명주기를 따른다.

## 오류 매핑

### Admin 동기화와 활성화

| 상황 | backoffice 응답 | 조치 |
|---|---|---|
| 숫자 `characterId`에 해당하는 로컬 원장 행이 없음 | `404` | 올바른 Admin 응답의 숫자 `id`를 사용한다. |
| 원장 `characterUid`가 chat-svc에 발행되지 않음 | `422 uid_mismatch` | Quest v4의 캐릭터 UID와 발행 상태를 확인한다. |
| 캐릭터 UID, 챕터 UID 집합, 슬롯 번호가 원장과 다르거나 UID가 중복됨 | `422 uid_mismatch` | 원장이 발급한 모든 UID를 콘텐츠에 그대로 기록한다. |
| mode, 진입 단계, title, goal 또는 turn limit이 유효하지 않음 | `422 stage_mismatch` | `CHAPTER`와 `FREE_CHAT`의 mode별 계약을 확인한다. |
| 활성화 시 chapter revision을 포함한 전체 원장이 완전하지 않음 | `422 not_chat_ready` | 모든 행을 다시 발행·동기화하고 `chatReady`를 확인한다. |
| chat-svc timeout, 비정상 응답 또는 서비스 설정 누락 | `503 catalog_unavailable` | chat-svc 상태와 backoffice의 내부 서비스 설정을 확인한 뒤 재시도한다. |

위 오류가 발생하면 UID를 슬러그로 변환하거나 다른 경로로 재시도하지 않는다.

### 사용자 세션 위임

| 상황 | 응답 |
|---|---|
| 형식이 잘못된 UID | chat-svc가 `422`를 반환한다. |
| 발행되지 않은 `characterUid` | chat-svc가 `404 CHARACTER_NOT_FOUND`를 반환한다. |
| 해당 캐릭터에 속하지 않은 `chapterUid` | chat-svc가 `400 CHAPTER_NOT_IN_CHARACTER`를 반환한다. |
| 신규 세션 생성 중 chat-svc 연결 실패 | api-svc가 재시도 가능한 `502`를 반환한다. |

## 활성화 후 스모크

실제 앱 JWT를 사용하여 다음 순서로 확인한다.

1. api-svc 공개 경로의 숫자 `characterId`로 같은 로컬 캐릭터를 조회한다.
2. 같은 사용자와 `characterUid`의 api-svc 진행 조회를 두 번 호출하여 단계와 PASS 정산이 유지되는지 확인한다.
3. 첫 번째 `chapterUid`로 세션을 열고 `runId`가 생성되는지 확인한다.
4. message와 opening 스트리밍이 terminal SSE 이벤트까지 도달하는지 확인한다.
5. finalize 후 두 번째 챕터가 열리고, 세 번째 챕터 완료 뒤 관계 완료와 FREE_CHAT 해금 상태가 보이는지 확인한다.

스모크 중 슬러그를 바꾸거나 누락해도 동일한 UID의 journey, run, 활성 상태와 콘텐츠 순서가
달라지면 안 된다.
