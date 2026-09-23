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

> ⚠️ Contradiction: slot 생성 권위에는 독립적인 불일치가 남아 있다.
>
> 이 온보딩과 현재 backoffice의 `create_character()`는 backoffice가 모든 slot UID를 발급한다고
> 설명하지만, [ADR-0017](../llmwiki/decisions/ADR-0020-conversation-progression-ownership.md) §8은
> deploy seed가 slot을 만들고 backoffice는 내용만 동기화한다고 설명한다. 현재 생성 API와 seed
> snapshot을 모두 유지하며, 별도 소유권 결정 없이 어느 쓰기 경로도 제거하지 않는다.

3+1은 현재 기본 생성 template이다. 통합된 platform schema/sync와 backoffice 저작 검증은
고정 편성 개수나 번호별 진입 단계 표를 강제하지 않는다. 대신 nonempty contiguous ledger,
UID 전역 유일성, 알려진 stage, predecessor continuity와
`(mode = 'FREE_CHAT') = (turn_limit IS NULL)` 계약을 검증한다. 편성 정책의 과거 전환 항목은
통합되었으며, 위 slot 생성 권위의 불일치와는 별개다.

관계 진행의 정본은 api-svc의 `member_character.stage`와 run별
`member_chapter_settlement` 원장이다. chat-svc의 `user_id × characterUid` journey는 run 재개와
전사 carryover 같은 엔진 내부 계산에 남지만 제품 진행의 정본은 아니다. chat-svc는 run 결과를
판정하고 api-svc가 그 settlement를 멱등하게 반영한다. 이 소유권은 ADR-0015를 대체한
[ADR-0017](../llmwiki/decisions/ADR-0020-conversation-progression-ownership.md)을 따른다.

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

생성 응답의 숫자 `id`는 이후 Admin 작업에 사용한다. backoffice는 `characterUid`와 응답의
모든 `chapterSlots[].chapterUid`를 공유 원장에 발급한다. 다음 응답은 기존 저작 흐름이
사용하는 3+1 기본 생성 template이며, 원격 schema/sync가 이 개수·위치·진입 단계 조합을
강제한다는 뜻은 아니다. 응답이 제공한 핵심 필드를 모두 기록한다.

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

relationship-quest-chat의 `data/`에 페르소나, 관계 프로필, 퀘스트와 플랫폼 원장의 실제
chapter 편성을 저작한다. 아래 Quest는 3+1 기본 생성 template의 예시다.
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

예시 배열의 앞 세 항목은 `CHAPTER`, 네 번째 항목은 `FREE_CHAT`인 기본 template이다. 실제
편성에서는 플랫폼 원장이 모든 `CHAPTER`와 `FREE_CHAT` UID를 발급하며, backoffice는 catalog의
전체 항목을 원장과 대조해 `character_chapter`에 동기화한다. 원격 schema/sync는
`turnLimit=null`인 항목만 `FREE_CHAT`으로 일치시키며 고정 개수나 번호별 진입 단계 표를 강제하지 않는다.
gate·assessment·final dialogue 같은 저작 규칙은 backoffice의 승인된 완화 정책을 따른다.

각 chapter에는 실제 opening source가 하나 이상 있어야 한다. 우선순위는 authored character
definition `opening`, progression `dialogue.openingBlock`, shared v2 writer
`openingTurnBlock` 순서다. legacy importer의 mode별 block 규칙은 별도로 유지하며, 이 저작 완화로
과거 loader 계약을 바꾸지 않는다.

### 3. Quest v4를 발행하고 검증한다

relationship-quest-chat의 `docs/character-authoring/` 가이드에 따라 콘텐츠를 발행하고
검증한다.

```bash
uv run relationship-quest-content publish --data-dir data
uv run relationship-quest-content verify --data-dir data
```

활성 release와 pointer는 Quest v4를 가리켜야 한다. chat-svc의 UID 경로가 같은
`characterUid`와 플랫폼 원장에 있는 전체 chapter의 `chapterUid`를 반환하는지 확인한다.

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
원장 배열의 모양이나 `synced_at`을 runtime gate로 사용하지 않는다. 원격 schema/sync 계약에
맞춘 관리 진단은 다음 조건을 요구한다.

1. catalog의 `characterUid`와 전체 `chapterUid` 집합이 플랫폼 원장과 같고, UID와 번호가
   중복되지 않아야 한다.
2. 각 행은 `(mode = 'FREE_CHAT') = (turn_limit IS NULL)` 계약을 만족해야 한다. 고정 편성 개수나
   번호별 진입 단계 표는 schema/sync 진단 조건이 아니다. 알려진 `entryStage`이며 같은 원장
   slot과 일치하는지는 계속 검증한다.
3. 동기화 대상 행에는 필요한 title, goal, chapter revision과 동기화 시각이 있어야 한다.

선택적 슬러그의 유무, 중복과 변경은 이 계산에 포함하지 않는다.

관리 목록과 authoring ledger의 `chatReady`는 매 진단마다 현재 catalog를 read-only로 다시
비교한다. 이 진단은 저장된 chapter나 activation field를 update/sync하지 않는다. catalog가
unavailable, incompatible, stale, UID가 불일치하거나 전체 목록의 bounded wait 안에 검증되지 않으면
`chatReady=false`다. 목록은 최대 8개의 catalog-only worker를 기존 catalog timeout 한 번의 전체
deadline 안에서 실행하며, 완료되지 않은 행은 false로 남긴다. 따라서 false는 content defect만이
아니라 현재 미검증 상태일 수 있으며 `chatEnabled`나 `isActive`를 자동으로 끄지 않는다.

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

긴급 채팅 차단은 sole-field `{"chatEnabled":false}` PATCH로 수행할 수 있다. 이 요청은 catalog를
호출하지 않고 `chatEnabled`만 false로 저장하며 `isActive`와 chapter 원장은 유지한다. 응답의
`chatReady=false`는 보수적인 미검증 값이므로 이후 일반 목록/원장 진단에서 다시 확인한다. 다른
metadata나 activation field를 함께 보내면 일반 final-state catalog 검증을 건너뛸 수 없다.

## FREE_CHAT-only runtime eligibility

FREE_CHAT-only 팩은 저작, 실제 background evidence, 독립 review와 발행을 수행할 수 있다. 그러나
content `chatReady`는 사용자별 runtime eligibility가 아니다. 현재 chat-svc는 owner history가 없거나
predecessor/prior-call archive가 비어 있는 신규 사용자의 첫 FREE_CHAT-only call을
`CHAPTER_LOCKED`로 거부한다. fresh-user 첫 call을 허용하는 변경은 별도 product/runtime 승인이
필요하며, 이 온보딩의 flexible authoring을 근거로 runtime 지원을 주장하지 않는다.

FREE_CHAT-only 최초 revision은 허구의 `FULL_JOURNEY`를 만들지 않고 모든 실제 FREE_CHAT
background evidence를 제출한다. 별도의 공통 CHARACTER_DIALOGUE/SAFETY_STYLE 시나리오는 승인되지
않았으며, actual-background evidence와 독립 review가 현재 gate다.

## Deployment prerequisites

최종 owner schema head는 platform api-svc의 `093_character_voice_language`(캐릭터 음성 묶음·언어별
Voice UUID, ADR-0025)와 chat-svc의 `0025_release_chapter_locale`이다. backoffice는 chat schema consumer/writer이지 새 migration owner가
아니다. 이 작업은 live RDS를 조회하거나 migration하지 않았으므로 배포 직전에 두 owner head와 구
authoring migration의 미배포 전제를 확인한다. 전제가 다르면 rollout을 중단한다. platform `057_drop_stage_opening_columns`
downgrade는 opening column을 다시 만들지만 삭제된 값은 복구하지 못한다. platform `060_character_voice_uuid`
downgrade도 `voice` 표와 정수 `voice_id` 컬럼의 모양만 되살리고 값은 복구하지 못한다(새 캐릭터의 처음 Voice UUID 는
시드 번들이 싣고 이후 정본은 api-svc DB 의 `character.voice_id` 다. 어드민에서 바꾼 값은 번들에 없으므로 시드로
되살아나지 않는다).

## 오류 매핑

### Admin 동기화와 활성화

| 상황 | backoffice 응답 | 조치 |
|---|---|---|
| 숫자 `characterId`에 해당하는 로컬 원장 행이 없음 | `404` | 올바른 Admin 응답의 숫자 `id`를 사용한다. |
| 원장 `characterUid`가 chat-svc에 발행되지 않음 | `422 uid_mismatch` | Quest v4의 캐릭터 UID와 발행 상태를 확인한다. |
| 캐릭터 UID, 챕터 UID 집합, 슬롯 번호가 원장과 다르거나 UID가 중복됨 | `422 uid_mismatch` | 원장이 발급한 모든 UID를 콘텐츠에 그대로 기록한다. |
| mode와 nullable turn limit의 조합, title, goal 또는 revision이 유효하지 않음 | `422 stage_mismatch` | `(mode = 'FREE_CHAT') = (turn_limit IS NULL)` 계약과 catalog 내용을 확인한다. |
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
3. 실제 progression이 있으면 첫 progression `chapterUid`로 세션을 열고 `runId`가 생성되는지 확인한다.
4. message와 opening 스트리밍이 terminal SSE 이벤트까지 도달하는지 확인한다.
5. 실제 progression을 순서대로 finalize한 뒤 다음 chapter와 관계 상태가 원장 계약대로 전진하는지 확인한다.
6. FREE_CHAT-only 팩은 위 runtime eligibility 선행 조건을 충족한 별도 사용자로 session을 확인한다.

스모크 중 슬러그를 바꾸거나 누락해도 동일한 UID의 journey, run, 활성 상태와 콘텐츠 순서가
달라지면 안 된다.
