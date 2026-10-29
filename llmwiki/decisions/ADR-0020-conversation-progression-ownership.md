---
schema_version: "llmwiki-1.0"
id: "ADR-0020"
type: "decision"
title: "Conversation Progression Ownership between api-svc and chat-svc"
description: "Make api-svc the source of truth for a member's relationship progression with a character, reduce chat-svc to a judging and generating engine that holds no veto over progression, and move playthrough completion out of chat-svc"
status: "draft"
owners:
  - "TBD"
tags:
  - "relationship"
  - "chat"
  - "boundary"
  - "ownership"
  - "gating"
applies_to:
  - "app/services/character/availability.py"
  - "app/services/character/chat_svc.py"
  - "app/services/chat_stream/context.py"
  - "app/models/character/character_chapter.py"
  - "app/models/member/member_character.py"
  - "alembic/versions/052_character_chapter_mode.py"
  - "scripts/seed.py"
source_refs:
  - kind: "raw"
    path: "llmwiki/raw/2026-09-09-chat-owned-lifecycle-execution.md"
  - kind: "raw"
    path: "llmwiki/raw/2026-09-09-chat-stream-reconciliation-capacity.md"
  - kind: "raw"
    path: "llmwiki/raw/2026-09-08-api-shared-capacity.md"
  - kind: "raw"
    path: "llmwiki/raw/2026-09-08-chat-history-retrieval-simplification.md"
  - kind: "raw"
    path: "llmwiki/raw/2026-09-07-durable-call-finalization.md"
  - kind: "raw"
    path: "llmwiki/raw/2026-10-30-call-end-marker-every-close.md"
  - kind: "human"
    ref: "사용자 결정 — 사용자가 그 캐릭터의 관계진행정도는 api-svc가 가진다. chat-svc는 run 결과로 관계가 진행되는지 판정만 하고, 관계 진행상황에 따라 출력값을 조절하는 역할을 하는거지 (2026-09-05)"
  - kind: "human"
    ref: "사용자 결정 — 경계선은 제품 어휘까지만. 4축 원점수·novelty decay는 chat-svc가 계속 소유한다 (2026-09-05)"
  - kind: "human"
    ref: "사용자 결정 — 거부권이 필요없는거 아니냐? 소유권이 api-svc고 chat-svc는 엔진인데 (2026-09-05)"
  - kind: "human"
    ref: "사용자 결정 — '마지막 챕터인가'도 알 필요가 없다. 봐야 한다면 그건 게이트가 아니라 테스트의 영역이다 (2026-09-05)"
  - kind: "observation"
    ref: "dev 스트리밍 전량 409 CHAT_STREAM_NOT_AVAILABLE (2026-09-05) — is_chat_ready 게이트가 원장 사본의 모양으로 대화를 잠갔다"
related_docs:
  - "../raw/2026-09-09-chat-stream-reconciliation-capacity.md"
  - "../raw/2026-09-07-durable-call-finalization.md"
  - "ADR-0015-relationship-stage-progression.md"
  - "ADR-0008-character-chat-port.md"
  - "ADR-0016-clip-stage-sets.md"
verification: "corroborated"
created_at: "2026-09-05"
updated_at: "2026-10-30"
review_after: "2027-03-05"
---
> 2026-09-08: 저장 구조·내부 식별자 이름은 [ADR-0019](ADR-0019-stage-consolidation.md)가 갱신한다. chapter와 stage는 같은 비즈니스 단계이며 기존 외부 계약과 진행 소유권은 유지한다.

# Context

회원×캐릭터의 **관계 진행 정도**(어디까지 갔는가, 자유대화가 열렸는가)를 지금 두 서비스가 나눠 갖고 있고, 그 원장에 쓰는 경로가 설계 없이 이동했다.

- **chat-svc** — playthrough·journey·카드 상태·자유대화 해금·다음 챕터 지목까지 계산하는 실질 정본이다(`application/journey.py:495-622`, `application/chapter_close.py:59-86`). 다만 **저장하지 않는다** — 호출할 때마다 run 원장에서 파생한다. 그 함수의 docstring이 그것을 명시한다: "Free-chat access is an earned capability derived from any completed playthrough, not a mutable boolean copied into another table."
- **api-svc** — `character_chapter` 사본을 갖고, 그 사본의 **모양**으로 스트리밍을 연다(`app/services/character/availability.py`의 `is_chat_ready` → `app/services/chat_stream/context.py`).

문서 셋도 서로 어긋난다.

| 문서 | 진행의 정본을 누구로 정했나 |
|---|---|
| `ADR-0015`(2026-08-03, draft) | api-svc `member_character.stage` — 단 "통화 미션 3단계" 시절 모델 |
| chat-svc `docs/superpowers/specs/2026-08-31-character-chapter-uid-canonical-identity-design.md` §12 | chat-svc journey의 완료 상태와 관계 단계 |
| `app/services/character/chat_svc.py:1-9` | 코드가 chat-svc를 정본으로 삼으면서 "⚠️ ADR-0015와 어긋난다. ADR을 갱신할지 결정이 필요하다"고 자백 |

## 가장 날카로운 사실 — 검증기가 관문으로 남았다

`is_chat_ready`는 `de6bf4d`(2026-08-31)에서 **"우리 sync가 성공했는가"를 확인하는 검증기**로 태어났다. 술어에 `synced_at`이 들어 있는 것이 증거다 — 그것은 콘텐츠의 속성이 아니라 **api-svc가 직접 수행한 sync 액션이 남긴 흔적**이다. 당시엔 쓰기와 읽기가 한 프로세스 안에 있어 의미가 있었다.

그 sync가 api-svc를 떠난 뒤(`fffc001` 9/1, `0009d6f` 9/4), 12분 간격의 두 커밋(`a8c9c64`·`d588c15`)이 **떠나간 sync를 검증하던 술어를 더 조이면서 대화 진입 게이트로 계속 썼다.** 검증 대상이 사라졌는데 검증기가 관문으로 남았다.

`a8c9c64`의 diff가 그 간극을 이미 드러낸다 — 프로덕션 변경은 `availability.py` 한 파일인데 나머지 6개 테스트 파일이 전부 `for number in (1,2,3)` → `(1,2,3,4)` 픽스처 확장이다. **테스트는 손으로 4번 슬롯을 만들어 통과시켰고, 프로덕션에는 그것을 만들 경로가 없었다.** 그리고 이 게이트를 정당화하는 ADR도 CONTRACT도 llmwiki에 없다.

2026-09-05 dev 스트리밍이 전량 409(`CHAT_STREAM_NOT_AVAILABLE`)로 막힌 것이 그 결과다.

## ADR-0015가 준 권위는 이미 코드에 없다

ADR-0015가 `member_character.stage`에 권위를 부여한 근거는 둘이었다 — §2 통화 종료 시 api-svc가 직접 판정, §4 `stage < 3`이면 채팅 403. **둘 다 지금 코드에 없다.** 판정은 chat-svc `finalize`의 `settlement.outcome`이 하고, 403 게이트는 구현된 적이 없다. `stage`를 읽는 곳은 전부 뱃지·클립 세트 선택·말투 밴드 같은 표시용이고 **어떤 게이트도 이 값을 읽지 않는다.** 즉 그 컬럼은 이미 사실상 projection이다.

## 원장에 쓰는 주체가 조용히 이동했다

`character_chapter`에 런타임으로 쓰는 코드는 backoffice 두 곳뿐이다(`ledger.py` INSERT, `chapter_sync.py` UPDATE). api-svc의 같은 파일들은 삭제됐다.

그런데 **그 backoffice는 어디에도 배포돼 있지 않다** — `.github` 없음, deployments 매핑 없음, 배포 산출물 0개. 게다가 rev 052 이후 스키마와 깨져 있다(모델에 `mode`·`entry_stage`가 없고 `FREE_CHAT` 문자열이 코드 전체에 0회). **dev의 챕터 행은 api-svc의 seed 번들이 넣었다**(`scripts/seed.py`의 `SEED_TABLES` + `data/seed/content.json`, `alembic_revision: 052`).

즉 게이트를 올린 것보다, **원장에 쓰는 일이 "어드민 API"에서 "배포 시점 seed"로 조용히 옮겨갔고 그 계약이 어디에도 없다**는 것이 더 근본이다.

# Problem

1. **정본이 둘이다.** 같은 사실을 두 서비스가 각자 계산하고, 게이트를 가진 쪽과 정본을 가진 쪽이 다르다.
2. **엔진에 비즈니스 흐름이 강결합돼 있다.** chat-svc가 "다음에 뭘 열지", "여정이 끝났는지", "자유대화가 열리는지"까지 판정한다.
3. **원장에 쓰는 주체가 계약으로 존재하지 않는다.** 어드민 API도 seed도 아무도 정하지 않았다.
4. **게이트의 근거가 사본의 모양이다.** 사본을 채우는 계약이 없는 상태에서 그 모양으로 전 기능을 잠그면 2026-09-05 같은 일이 반복된다.

# Decision

## 1. 소유권 선언 — 경계선은 제품 어휘에 긋는다

| 개념 | 정본 |
|---|---|
| 회원×캐릭터의 **관계 진행 정도**(단계, 통과한 챕터, 자유대화 해금, 다음에 열 챕터) | **api-svc** |
| **여정 완주 판정**("이 캐릭터 스토리를 다 봤다") | **api-svc** |
| 캐릭터·챕터 **UID 발급** | api-svc(현행 유지) |
| 챕터 **콘텐츠**(제목·목표·턴 예산·프롬프트·리비전·배경·편성) | chat-svc |
| run 결과의 **판정**(진행에 해당하는가, reason code, 목표 단계) | chat-svc |
| **응답 생성**과 진행 상태에 따른 출력 조절 | chat-svc |
| **엔진 계량**(4축 원점수, novelty decay, evidence 원장, assessor 규칙 버전) | chat-svc |
| **run 축 상태**(playthrough, chapter_run, 전사, 정산) | chat-svc |

api-svc가 갖는 것은 **제품이 말로 하는 사실**뿐이다. 4축 원점수·novelty decay·evidence는 chat-svc가 계속 소유한다. 그것까지 옮기면 **api-svc가 assessor 어휘와 규칙 버전(`relationship-rules-v1`/`v2`)을 알게 되어** 같은 원칙을 반대 축에서 깬다.

**chat-svc의 `character_journey` 계산은 남는다.** api-svc를 위한 서비스가 아니라 **엔진이 자기 일을 하려면 스스로 필요한 것**이기 때문이다 — 세션 재개 판단(`journey.py:683-690`)과 전사 carryover 계보 선택(`_latest_passed_predecessor_id`, `:731-737`)이 그 계산을 쓴다. 바뀌는 것은 `GET /v1/me/characters/{characterUid}/journey`가 **제품 API에서 내려온다**는 것뿐이다. 앱은 api-svc를 읽고, api-svc는 평소에 그 경로를 부르지 않는다.

## 2. 경계 계약의 모양

- api-svc → chat-svc: `characterUid`, 열려는 `chapterUid`, 필요한 만큼의 진행 문맥
- chat-svc → api-svc: 턴 응답 + **판정 결과**. 이미 있는 `settlement` DTO가 그 모양이다
- **chat-svc는 "다음에 뭘 열지"를 지목하지 않는다.** 지금의 `unlockedChapterUid`·`settlement.nextChapterUid`는 api-svc가 판정과 콘텐츠 목록으로 계산한다

실제로 api-svc가 실어 보낼 것은 작다. 프롬프트가 쓰는 것은 챕터 계약의 `entryStage`(chat-svc 콘텐츠가 이미 가짐)와 전사 carryover(chat-svc가 계보로 이미 가짐)이기 때문이다. 남는 것은 **"어느 챕터를 여는가"** 하나에 가깝다.

## 3. 엔진은 진행에 대한 거부권을 갖지 않는다

지금 `resume_or_create_session`은 자기 원장으로 다시 입장을 막는다. 소유권을 선언해도 어긋나면 chat-svc가 이긴다. 없애는 것과 남기는 것의 기준은 **"내가 그 상태를 만들 수 없다"인가**이다. **"그 사용자는 자격이 없다"는 엔진의 말이 아니다.**

> 2026-09-22 주석: 이 절은 chat-svc 세션 생성의 거부권 논의다. api-svc 쪽 통화 재진입 정책은 [ADR-0024](ADR-0024-resumable-call.md)이 소유한다 — 살아 있는 run 의 통화는 같은 call_id 로 이어진다.

| chat-svc `application/journey.py` 검사 | 성격 | 처리 |
|---|---|---|
| `:691` `LOCKED`(카드 상태 판정) | 진행 판단 | **제거** |
| `:693` `already been passed`(재도전 금지) | 제품 규칙 | **제거** |
| `:787-788` carryover 조립 중 선행 PASS run 부재 | 조립 불가 | 유지 |
| `:188-191` 레거시 `POST /v1/runs`의 새 playthrough 경로 | 조립 불가 | 유지 |
| `:689` `activeRunId` 재개 | 자기 run 상태 | 유지 |
| `:718-729` `another chapter session is already in progress` | 저장소 불변식 | 유지 |
| `:646` 빈 멱등키 · `:662-666` 멱등키 재사용 | 명령 경계 검증 | 유지 |
| `:649` `background is FREE_CHAT only` | 입력 검증 | 유지 |

`:787-788`이 남는 것은 이 결정과 어긋나지 않는다. 그것은 "그 사용자는 자격이 없다"가 아니라 **"이 챕터는 앞 챕터 전사를 프롬프트에 넣도록 저작됐는데 그 전사가 없다"**이다. 자연스러운 관문이 이미 거기 있고, 그것이 옳은 관문이다.

앞의 두 줄을 없애면 **2026-09-05 dev를 막은 실패 형태가 구조적으로 사라진다** — 원장 사본의 모양이 대화를 잠그는 일 자체가 없어진다.

## 4. 완주 판정을 분리한다

chat-svc의 `complete_playthrough` 플래그 하나에 성격이 다른 둘이 묶여 있다.

| 묶인 것 | 성격 | 정본 |
|---|---|---|
| playthrough를 닫고 ACTIVE 인덱스에서 뺀다 | run 컨테이너 관리 | chat-svc |
| **"이 캐릭터 스토리를 다 봤다" → 자유대화 해금** | 제품 판정 | **api-svc** |

`chapter_close.py:601-607`(동일 계산이 `:279-287`)이 "PASS + 마지막 게이트 챕터 + 선행 전부 이 계보"로 `completing_playthrough`를 세운다. 자유대화 해금은 오직 이 전이 하나에 걸려 있다(`journey.py:613-614`, `_free_chat_card:471-476`, `_create_free_chat:337-341`).

풀면 통화는 여전히 함부로 열리지 않는다 — `_create_free_chat:364-368`이 `_passed_predecessor_archives`로 선행 전사를 조립해야 하고, 없으면 거절한다(§3의 "유지" 쪽).

## 5. chat-svc는 편성 배열의 위치를 읽지 않는다

`_last_gated_chapter_uid`(`chapter_close.py:78-86`)의 호출자는 §4의 두 곳뿐이므로 완주 판정이 나가면 **함수째 죽는다.** 형제 함수 `_next_chapter_uid`(`:59-75`)는 §2에서 이미 제거 대상이다. 둘 다 `journey_chapters` 배열의 **위치**를 읽는다(`enumerate` + `[index+1:]`, `gated[-1]`).

둘이 함께 사라지면 chat-svc에 남는 것은 챕터 계약이 스스로 말하는 것뿐이다 — `required_predecessors`("이 챕터는 이런 전사를 요구한다"), `turn_limit`의 부재(FREE_CHAT 판별자), `current_content` 조회 성공("내가 서빙하는 챕터인가"). **전역 편성에서의 위치는 제품 지식이고, 챕터가 스스로 요구하는 것은 콘텐츠 지식이다.**

이것은 새 원칙이 아니라 **집 규칙의 확장**이다. chat-svc `CLAUDE.md` §9-26이 이미 "FREE_CHAT은 gate·turn_limit·assessment의 부재로 표현하고 런타임에 `mode` 분기를 넣지 않는다"를 못박았고, 편성 정합성은 이미 발행 시점 검증의 몫이다(§9-27 `scripts/verify_platform_uid_alignment.py`, `tests/test_served_bundle_invariants.py`). **편성을 봐야 한다면 그것은 런타임 게이트가 아니라 테스트·발행 검증의 영역이다.**

기계적 가드: **`journey_chapters`를 인덱스·슬라이스·`[-1]`로 읽지 않는다.**

## 6. 활성화 게이트의 근거를 교체한다

`is_chat_ready`가 지금 검사하는 것은 **api-svc가 가진 사본의 모양**이다. 사본을 채우는 계약이 없는 상태에서 그 모양으로 전 기능을 잠그면 같은 사고가 반복된다.

게이트의 근거를 **"콘텐츠 정본(chat-svc catalog)이 활성화 가능한 편성인가"**로 옮긴다. `GET /v1/characters/{characterUid}`가 이미 `chapters[]`에 `mode`·`turnLimit`·`entryStage`를 전부 준다(chat-svc `application/catalog.py`).

특히 `synced_at`은 게이트에서 제거한다 — 그것을 남긴 sync는 이 서비스를 떠났다.

## 7. FREE_CHAT의 판별자를 `turn_limit` 부재 하나로 통일한다

chat-svc 규약(`CLAUDE.md` §9-26, `domain/chapter/contract.py`)은 이미 부재값으로 표현하고, 실제 판별자는 `turn_limit is None` 하나다(`application/journey.py:290-309`).

api-svc의 CHECK 제약은 반대로 `mode`·`entry_stage`·`number >= 4`·`turn_limit IS NULL` 넷을 중복 인코딩한다(`alembic/versions/052_character_chapter_mode.py`). **판별자를 `turn_limit` 부재 하나로 통일하고 나머지는 파생·표시용으로 강등한다.** 같은 마이그레이션의 `number BETWEEN 1 AND 3`은 "게이트 챕터는 정확히 3개"를 스키마에 못박은 것이라 §5와 같은 이유로 폐기 대상이다.

**이행됨(2026-09-06).** `alembic/versions/056_chapter_contract_relax.py`가 그 CHECK를 `(mode = 'FREE_CHAT') = (turn_limit IS NULL)` 하나로 줄였다 — 번호 범위와 번호↔진입 단계 표가 사라졌다. backoffice의 `chapter_sync.py`도 `number >= 4` 대신 `turnLimit` 부재로 갈리고, 편성의 개수·단계를 더 이상 검사하지 않는다.

## 8. `character_chapter`에 쓰는 주체를 계약으로 만든다

**배포 시점 seed가 정식 경로다.** dev의 행을 실제로 넣은 것이 그것이고, 그 외에 살아 있는 쓰기 주체가 없다. 이 ADR은 그것을 사후 승인하는 것이 아니라 **계약으로 승격**한다 — seed 번들이 원장을 채우고, 그 번들의 `alembic_revision`이 스키마와 맞는지 배포가 검증한다.

**쓰기 주체는 둘이고, 겹치지 않는 축을 쓴다**(2026-09-06 개정). 처음 이 ADR을 쓸 때 backoffice는 rev 052 이후 스키마와 깨져 있어 "쓰기 주체가 아니다"라고 적었지만, 그 선행 조건(`mode`·`entry_stage` 이식, 3슬롯 하드코딩 제거)이 충족됐다.

- **seed** 는 **슬롯 자체**를 만든다 — 배포 시점에 원장을 채우고, 번들의 `alembic_revision`이 스키마와 맞는지 배포가 검증한다.
- **backoffice** 는 **슬롯의 내용**을 chat-svc 카탈로그로 동기화한다(`chapter_sync.py`). 슬롯의 신원(`chapter_uid`·`number`)은 건드리지 않고 제목·목표·`turn_limit`·리비전만 갱신한다.

둘이 같은 행을 쓰지만 축이 다르므로 마지막 쓰기가 이기는 경합이 없다. 대신 지켜야 할 것이 하나 있다 — **모델 정의는 두 트리에 동시에 반영한다.** backoffice는 스키마를 소유하지 않고(`pyproject.toml`: "owns no schema") api-svc의 마이그레이션 위에서 돌기 때문에, 제약이 갈라지면 한쪽이 통과시킨 행을 다른 쪽이 거절한다.

# Decision Rationale

- **게이트를 정본 옆에 두는 두 방법의 비용이 다르다.** 게이트를 chat-svc로 옮기면 모든 대화 진입이 chat-svc **동기 조회에 걸려 가용성이 결합**되고, chat-svc가 죽으면 목록 화면까지 막힌다. 상태를 api-svc로 가져오면 게이트가 로컬 조회가 된다. 이 결정의 실질 이득 대부분이 여기서 나온다.
- **해금은 상품이다.** 자유대화 해금이 구독·결제와 얽히면 그 판단은 결제·권한과 같은 트랜잭션 안에 있어야 한다. chat-svc에 있으면 분산 트랜잭션이 된다.
- **`member_character.stage`를 읽는 곳은 이미 전부 회원 축 표시다**(뱃지·클립 세트·말투 밴드). 정본을 이쪽으로 되돌리는 데 실질적 저항이 없다.
- **운영 개입이 가능해진다.** "이 사용자 진행을 한 칸 되돌려줘"는 파생 모델에서 run 원장을 조작해야 해 사실상 불가능하지만, 저장 모델에서는 한 행 수정이다.
- **엔진은 입력 → 출력에 가까워진다.** 같은 입력이 chat-svc DB 상태에 따라 다른 결과를 내는 지점이 줄어 재현·테스트·재사용이 쉬워진다.

# Alternatives Considered

- **반대 방향** — chat-svc가 관계 진행까지 소유하고 api-svc는 읽기용 projection만 갖는다.
- 두 서비스 모두 저장하고 주기적으로 대조한다.
- 진행을 저장하지 않고 매 요청 chat-svc에서 파생한다(현행 유지).
- 완주 판정만 chat-svc에 남기고 나머지를 api-svc로 옮긴다.

# Why Alternatives Are Not Selected Now

반대 방향은 지금 코드가 사실상 그 모양이고 이관 비용도 더 싸지만(api-svc 사본만 지우면 된다), 게이트가 chat-svc 동기 조회에 걸려 **가용성이 결합**되고 해금이 결제와 다른 트랜잭션에 남는다. 양쪽 저장은 정본을 둘로 만드는 지금 문제를 이름만 바꿔 유지한다. 현행 유지는 2026-09-05 사고의 구조를 그대로 남긴다. 완주 판정만 chat-svc에 남기는 절충은 §4에서 본 대로 **재수행 회복 경로를 깨뜨린다** — 마지막 챕터의 PASS를 놓치면 playthrough가 이미 닫혀 재수행이 여정 초기화가 된다.

# Accepted Downsides And Technical Debt

- **파생이 저장이 된다.** `sticky PASS`처럼 이력 전체를 봐야 나오는 사실이 저장값이 되면 이벤트 유실에서 스스로 못 돌아온다. 완충은 chat-svc가 계산을 계속 갖는다는 것 하나다(§1) — 불일치 시 원장이 이긴다.
- **판정 전달은 두 서비스의 커밋에 걸친다.** api-svc는 정산할 run을 먼저 DB에 기록하고, chat-svc의 완료 결과를 반복 조회한다. 정산 원장·진행 반영·작업 완료 기록은 api-svc의 한 트랜잭션에서 커밋한다. 원격 응답 유실과 프로세스 재시작은 재조회로 복구하고, `run_id`별 원장이 중복 누적을 막는다. 장기 재시도가 필요한 장애는 운영자가 원인을 해결해야 한다.
- **api-svc는 진행의 정본이지만 진행을 만들어낼 수는 없다.** 챕터 2·3의 프롬프트에는 앞 챕터 PASS run의 전사가 원문 그대로 들어간다. run 없이 통과 처리를 하면 `_passed_predecessor_archives`가 조립에 실패해 열리지 않는다(§3). 운영 개입은 진행 **되돌리기**까지이며 없는 진행을 **부여**하지는 않는다. 부여하려면 전사 없이 여는 경로를 chat-svc에 신설해야 하고, 그것은 이 ADR의 범위 밖이다.
- **정산 전달은 기존 pull 계약을 유지한다(2026-09-07 개정).** api-svc가 `POST /v1/runs/{id}/finalize`를 호출한다. 프로세스 메모리에만 있던 예약은 DB 작업과 lease로 대체한다. chat-svc의 terminal delivery outbox에는 정산 이벤트를 추가하지 않는다. api-svc는 정산을 요청하고 반영하는 유일한 조정 주체이며, chat-svc는 판정과 동일 결과의 재응답을 담당한다.
- §4·§5는 chat-svc 도메인 중심을 건드리는 수술이라 이 결정에서 가장 큰 작업이다.

# Migration Order

실행은 이 ADR의 범위 밖이지만 순서는 여기서 정한다. dev 복구를 임시 패치가 아니라 첫 단계로 넣는다.

1. **dev 원장 상태 확인 후 복구** — 어느 조건이 깨졌는지 확인하고, seed 번들 적재가 정답이면 그 경로를 §8의 계약으로 승격한다.
2. **게이트 근거 교체**(§6) — `is_chat_ready`를 사본이 아니라 chat-svc catalog 기준으로. `synced_at` 제거.
3. **엔진 거부권 분류**(§3) — `journey.py:691`·`:693`만 걷어낸다. 저장소 불변식·입력 검증·조립 불가 검사는 손대지 않는다. 이 단계만으로 "사본의 모양이 대화를 잠근다"는 실패 형태가 없어진다.
4. **판정과 상태의 분리**(§1·§2·§4·§5) — chat-svc가 `settlement`만 돌려주고 진행 지목을 서빙에서 내린다. 완주 판정을 분리하고 `_last_gated_chapter_uid`·`_next_chapter_uid`를 삭제한다. api-svc가 진행 상태를 저장하고 다음에 열 챕터를 정한다. 정산 전달은 api-svc의 영속 작업이 기존 finalize API를 반복 호출하는 pull 방식으로 처리한다.
5. **사본 축소와 판별자 통일**(§7·§8) — `character_chapter`에서 표시 사본을 걷어내고 CHECK 제약을 `turn_limit` 부재 하나로 좁힌다. backoffice 되살리기/은퇴 결정을 집행한다.

# Durable Finalization (2026-09-07)

사용자는 iOS의 기존 종료·결과 화면 흐름을 유지하는 추천 범위를 선택했다. 응답 생성은 계속 inline으로 실행하며, 레거시 generation-worker를 되살리지 않는다.

## Durable Intent And Run Identity

`call_finalization_intent`는 통화와 실제 run의 내부 연결 및 명시적 종료 요청을 저장한다. `chat_run_finalization`은 run의 회원·캐릭터·챕터 UID, 호감도 기준값, 작업 상태와 정산 결과를 저장한다. 스트리밍 요청은 원격 run 생성 전에 해당 통화를 고정하고, 응답의 run 신원을 확인하여 연결한다. 이후 도착한 결과를 현재 단계나 최근 통화에 맞춰 추측하지 않는다. 이 내부 연결은 공개 통화 재개 API를 의미하지 않는다.

opening 중 원래 통화가 종료된 뒤 run 응답이 도착하면, `close_without_settlement`로 해당 run의 정리 작업을 영속적으로 예약한다. 새 통화에 그 run을 다시 연결하지 않으며, 판정이 이미 확정된 경우에는 확정 결과를 반영한다. abandon과 자동 또는 초기화 정산이 겹쳐 판정 없이 종료된 run은 명시적 종료가 수락되지 않았음을 확인한 뒤 정리한다.

종료를 수락하기 전에 연결된 run을 확인한다. run을 확인할 수 없는 기존 통화나 opening 취소는 기존 503을 반환하고 종료 요청을 수락한 상태로 만들지 않는다. FREE_CHAT에는 PASS/FAIL 정산이 없으므로 명시적 종료 응답의 지원 범위를 확장하지 않는다. reset·abandon도 고정된 run의 정리 요청을 DB에 먼저 기록하고, 작업자가 기존 원격 종료 API를 재시도한다. 판정 없이 종료된 것이 확인된 run에는 새로운 명시적 정산 종료 요청을 수락하지 않는다.

## Transaction And Concurrency Boundaries

새 SSE POST에서 검증한 첫 `accepted`의 generation 신원 기록과 terminal 확인 예약은 HTTP 응답을 시작하기 전 같은 DB 트랜잭션에서 처리한다. terminal 본문과 정본 이력은 이후 유한 결과 조회에서만 만든다. 작업자는 DB 시각을 기준으로 lease를 획득하고, 결과 반영 시 유효한 lease token을 다시 확인한다. 명시적 종료 요청은 요청 버전을 올리므로 먼저 시작한 자동 작업이 새 종료 요청을 지울 수 없다.

동일 회원·캐릭터의 종료 수락, 정산 반영, 새 통화 시작 및 abandon은 같은 pair lock을 먼저 획득한다. 정산 원장과 호감도 점수는 한 번만 반영한다. 경계를 넘는 값은 `(runId, turnNo)` 멱등키가 붙은 절대 점수이며 증감이 아니고, `chat_run_finalization.affinity_base` 기준 델타 계산은 더 이상 하지 않는다. 네트워크 호출과 대기는 DB 트랜잭션 밖에서 수행한다. 작업자는 별도의 짧은 세션을 사용하고, 애플리케이션 종료 시 transport와 engine보다 먼저 종료한다.

관계 진행의 원장은 `member_character.affinity_score` 하나다. 4축(`affinity_{axis}`)은 migration 080에서 실제로 삭제되었고 되살리지 않는다. 판정은 chat-svc가 계속한다. 단계 통과 여부와 게이지가 어떻게 움직이는지는 chat-svc가 정하고, 점수의 원장은 api-svc가 소유한다. 경계를 넘는 값은 `(runId, turnNo)` 멱등키가 붙은 **절대 점수**이며 델타가 아니다. 델타를 보내면 키 기록과 적용 사이의 크래시 창에서 이중 계상이 생긴다. 새 챕터 세션과 리트라이 모두 점수를 0에서 시작하며, 챕터를 넘어 이어지는 누적 게이지는 만들지 않는다. 이 결정은 2026-09-18에 확정되어 앞선 4축 누적 서술과 `affinity_base` 델타 계산을 대체한다.

chat-svc는 완료 진입과 새 생성 예약을 저장소에서 직렬화하고, 완료된 run에 대한 새 생성과 재시도를 거절한다. 만료된 inline generation lease는 해당 run 범위에서 회수하며, 이전 소유자의 늦은 결과 저장을 차단한다.

## Public Completion Contract

`POST /api/v1/calls/{id}/end`는 기존 완료 응답을 유지한다. 제한된 대기 안에 완료되지 않으면 `503 CHAT_SETTLEMENT_UNAVAILABLE`과 재시도 안내를 반환한다. 이미 수락한 작업은 HTTP 연결이 끊겨도 DB에 남고 작업자가 이어서 처리한다. 같은 통화의 재요청은 저장된 완료 결과를 반환한다. 미완료 상태를 200이나 202로 보내거나 성공·실패 판정을 만들어내지 않는다.

자동 정산은 관계 진행을 반영할 수 있지만 통화를 닫지 않는다. 통화를 `ended` 로 바꾸는 곳은 `finalization.close_call` 하나다. 사용자 종료·세션 거절·run 소실·재진입 때 지난 판 접기·포기·대화 기능이 꺼진 캐릭터 종료가 모두 이 함수를 지난다. 이 함수는 닫힌 시각에 `call_end` 마커를 한 번만 남기고, 통화 종료 시각과 마커 시각을 일치시킨다. 마커는 「통화가 끝났다」는 기록이며 어떻게 끝났는지는 담지 않는다([raw](../raw/2026-10-30-call-end-marker-every-close.md)). 대화방이 없으면 통화만 닫고 마커는 남기지 않는다. 새 통화는 필요한 이전 정산을 반영한 뒤 도전 단계를 고정한다. 이미 수락한 종료가 진행 중이면 시작·abandon은 충돌 응답으로 보호한다.

## Rollout And Limits

api-svc migration `059_durable_call_finalization`을 애플리케이션보다 먼저 적용한다. 새 테이블은 런타임 상태이므로 콘텐츠 seed에 포함하지 않는다. chat-svc 수정과 api-svc 작업자 배포를 함께 계획하며, 기존 메모리 예약을 DB로 소급 복원하거나 과거 통화의 run을 추측해서 연결하지 않는다.

재시도 횟수는 제한하지 않고 간격을 최대 60초로 제한한다. 외부 장애가 지속되면 완료도 지연되므로 작업의 대기 시간과 오류 원인을 운영에서 관찰해야 한다. 배포·실제 iOS 종단 검증은 코드 및 격리 DB 검증과 별도로 수행한다.

# Chat-Owned History Retrieval (2026-09-08 Amendment)

이미 Chat에 커밋된 대화를 다시 보여주는 요구에는 대화 본문 복제와 전달 워커가 필요하지 않다는 사용자 피드백을 반영한다. Chat이 새 스트리밍 대화 본문을 보관하며, API는 이력·목록·구버전 클립 맥락을 반환할 때 원본을 조회한다. API의 기존 정수 메시지 ID, 커서, 사진과 통화 마커는 유지한다.

## Reference Metadata And Request Identity

`chatting_history.chat_stream_turn_id`와 `chat_segment_index`는 Chat의 원본을 가리킨다. 사용자 본문은 -1, 캐릭터 세그먼트는 0부터 연결하며 참조 행의 `content`는 NULL이다. 같은 턴·인덱스는 한 행만 생성한다. 과거 행은 기존 본문과 ID를 그대로 유지하고 추측에 의한 일괄 연결이나 삭제를 하지 않는다. 기존 비스트리밍 생성 계약도 이번 변경 범위에 포함하지 않는다.

새 `chat_stream_turn`은 본문 대신 `user_message_fingerprint`를 저장한다. 공백은 Chat과 동일하게 정규화하며, 같은 키에 다른 요청이 들어오면 기존 충돌 계약을 적용한다. 원본 요청은 upstream 전송에만 일시적으로 사용한다. 이전 원장에 저장된 본문은 기존 재요청 비교 규칙을 유지한다.

## Finite Read And Autonomous Completion

`GET /v1/runs/{run_id}/generation?clientMessageId=...`은 소유권을 확인한 뒤 현재 생성 시도와 해당 terminal을 일관된 스냅샷으로 반환한다. 응답에는 확정 세그먼트와 원본 이벤트 시각이 들어가며 조회 자체는 생성이나 재시도를 시작하지 않는다. API는 미완료 턴의 참조·제어 상태를 멱등 반영하고, 본문은 ORM 밖의 응답 객체에만 채운다. 필요한 원본을 읽을 수 없으면 빈 본문 대신 재시도 가능한 503을 반환한다.

API는 메시지 생성 요청을 보내기 전에 정확한 run의 확인 작업을 기존 `chat_run_finalization`에 기록한다. 기존 정산 작업자가 미완료 생성 상태를 조회한 뒤 자동 정산 여부를 판단하므로, SSE 완료 응답이 유실되고 사용자가 돌아오지 않아도 진행할 수 있다. 한 번에 확인할 턴 수와 동시 조회 수를 제한하고 그 호출 시간을 lease에 포함한다. 명시적 종료와 abandon의 기존 동작을 유지한다. API에만 등록되고 Chat에 도착하지 않은 요청은 자동 확인이 계속 대기할 수 있으며, 명시적 종료·abandon을 통한 run 정리가 필요할 수 있다.

## Migration And Retirement

migration `061_chat_history_refs`를 새 API 코드보다 먼저 적용한다. 전환 중에는 새 생성 요청 유입을 잠시 중단하고 진행 중 요청의 완료 반영을 확인한다. Chat 조회 endpoint를 제공한 뒤 API를 전환하고 기존 전달 worker를 종료하며, 새 조회·정산 경로를 확인한 후 요청을 재개한다. 과도기 내부 terminal 수신 경로도 참조만 기록한다. Chat은 새 전달 큐를 등록하지 않으며 전용 worker와 실행 설정을 제거한다. 기존 전달 테이블과 migration은 보존한다.

참조 행이 생긴 이후에는 연결 컬럼을 삭제하는 단순 downgrade를 허용하지 않는다. 이전 API는 NULL 본문을 해석하지 못하므로 롤백 시 원본 연결과 본문 복원 방안을 먼저 준비해야 한다. Chat 장애 시 새 본문 조회도 영향을 받는 것이 이 설계의 비용이다. 실제 서비스 배포와 운영 데이터 정리는 코드 검증과 별도로 수행한다.

# Shared API Capacity (2026-09-08 Amendment)

[승인된 용량 범위](../raw/2026-09-08-api-shared-capacity.md)에 따라 원본 조회 제한을 프로세스에서 공유한다. 짧은 REST와 opening UUID 해석은 기본 8개, 이력·미리보기 조회는 8개, 정산 전용 HTTP는 4개로 제한하며, 합계가 연결 풀 20개를 넘을 수 없다. 대기 수와 시간도 제한하고 취소·오류 시 예약분을 반환한다. 요청별 본문 캐시는 유지하되 프로세스 공유 본문 캐시는 만들지 않는다. SSE의 별도 풀은 유지한다.

정산 실행은 lifespan이 소유하는 고정 작업자 풀로 모은다. `/end`와 `ensure_run`은 작업자를 깨우고 같은 run의 변경 알림과 묶음 조회를 공유한다. 요청이 직접 claim하거나 임시 작업자를 만들지 않는다. 관찰자 취소는 실행을 취소하지 않는다. 시도 제한 시간에는 공유 조회 대기와 원격 호출 시간을 포함하며 lease는 그보다 길다. 기존 DB 신원, lease token, 요청 버전, 완료 시에만 반환하는 200과 영속 재시도 수명은 유지한다.

취소 시 DB 정리를 기다리는 경로에는 유한한 DB 제한을 전제로 둔다. PostgreSQL 풀 획득·연결·SQL·잠금·클라이언트 명령 시간을 앱 엔진에서 직접 설정하고, 정산의 개별 DB 명령·세션 전체·정리에도 제한을 적용한다. 기존 DB 풀 크기 5개와 추가 연결 10개는 늘리지 않는다. 시도 제한은 249.75초를 유지하며, claim 커밋·취소 drain·재시도 기록·정리까지 포함한 기본 lease는 402.75초다. 이 값의 계산식과 설정 관계는 API Capacity Runtime에서 관리한다. 실제 PostgreSQL 시간 초과 검사는 명시적인 별도 검증 DB에서 수행한다.

클립 후보와 맥락은 짧은 트랜잭션에서 읽고 제공자 호출 전에 DB 연결을 반환한다. 실제 SDK의 클립 호출은 공유 동시성 제한을 적용한다(분류·planner 호출은 2026-09-29에 지웠다). RPM·TPM은 확인된 운영 할당량을 요구하며 기본 shadow는 할당량을 지어내지 않는다. 강제 적용 시 명시적인 출력 상한을 예약하고 `max_completion_tokens`로 전달한다. 프롬프트·모델·콘텐츠는 변경하지 않는다.

Chat의 새 용량 오류는 `503 ASSESSMENT_CAPACITY_EXCEEDED`, `retryable=true`, 1초 이상의 `Retry-After`를 공개 HTTP 경계까지 보존한다. 기존 `ASSESSMENT_BACKLOG`도 유지한다. 자세한 설정·제공자 할당량 검증·검증 범위는 [API Capacity Runtime](../../docs/api-capacity.md)에 기록한다.

# Durable Turn Reconciliation and Backlog Capacity (2026-09-09 Amendment)

[승인된 복구·적체 범위](../raw/2026-09-09-chat-stream-reconciliation-capacity.md)에 따라 `chat_stream_turn`의 미완료 참조 확인 순서를 DB에 영속화한다. 예정 시각 순으로 최대 32개를 claim하고 token·lease와 원격 generation 신원을 결과 저장 시 다시 확인한다. 404 누락은 1·2·4·8·16·30초 backoff로 뒤로 보내 뒤쪽의 준비된 결과가 굶지 않게 한다. 대상 턴을 명시한 복구는 backoff를 기다리지 않지만 활성 lease를 우회하지 않는다. 만료된 claim은 새 소유자가 회수하고 이전 소유자의 늦은 쓰기는 fence로 막는다.

한 묶음보다 많은 미완료 참조가 있어도 API가 이미 가진 정본 이력은 반환한다. 남은 복구 작업 때문에 이력 전체를 503으로 만들지 않는다. 유한 run의 `ABANDONED`와 완료된 FREE_CHAT에서는 원격 닫힘을 확인한 뒤 회원·캐릭터 pair lock 아래 종료 장벽을 먼저 저장한다. 새 admission과 첫 run 연결은 같은 장벽을 확인하고, 닫힌 통화의 미연결 행은 재연결할 수 없는 실패 tombstone으로 남긴다. 이후 새 조회에서도 해당 요청이 없을 때만 미접수 참조를 퇴역시키며, 정산 또는 판정 없는 종료 확정 직전에도 같은 lock 아래 미완료 참조를 다시 확인한다. 닫힘 전에 관찰한 404나 캐시된 누락은 퇴역 근거가 아니다.

회원·캐릭터별 `pending`·`streaming` 참조는 DB에서 64개로 제한하며 아직 run에 연결되지 않은 행도 센다. 같은 ID로 진행 중·완료 결과를 재조회하는 요청은 새 행을 만들지 않으므로 면제하고, 실패한 턴의 재제출은 다시 미완료가 되므로 예산을 사용한다. 상한을 넘은 새 message·opening은 upstream 호출과 SSE 시작 전에 `503 CHAT_STREAM_CAPACITY_EXCEEDED`, `retryable=true`, `Retry-After: 1`로 거절한다.

Chat의 알려진 오류는 허용된 status·code·필드와 16 KiB 이하 JSON envelope만 신뢰한다. 공개 응답은 code·retryable과 유효한 429·503 `Retry-After`만 보존하고 Chat의 원문 메시지나 내부 필드는 전달하지 않는다. 알 수 없거나 과대한 응답은 기존 `502 CHAT_STREAM_UNAVAILABLE`로 닫는다.

migration `065_turn_reconcile_schedule`은 기존 미완료 참조를 즉시 due 상태로 만들며 애플리케이션 배포보다 먼저 적용한다. claim을 drain하고 제거된 컬럼도 읽을 수 있는 reader를 준비하기 전에는 downgrade하지 않는다. 065 전의 가짜 제공자 부하 시험은 일반 100명 180/180턴과 high-100 800/800턴을 성공했지만, 065 이후의 과부하 재검증·1,000명·실제 provider·iOS 검증은 아직 완료하지 않았다. 세부 workload와 지연 수치는 [API Capacity Runtime](../../docs/api-capacity.md)에 둔다.

# Attempt Fence for Unacknowledged Dispatch (2026-10-27 Amendment)

API는 사용자 턴을 `pending`으로 먼저 기록한 뒤 `messages:stream`·`opening:stream`을 보낸다. 그 POST가 `accepted`로 이어지지 않으면 `GET …/generation`의 404는 "아직 job 없음"일 뿐이라 열린 run의 턴이 영원히 `pending`으로 남았다(dev K1: 정산 `GENERATION_PENDING` 정체, 같은 pair 새 통화의 `wait_for_pair` 503). 응답 코드로 "확정 거절"을 가리지 않는다. 같은 `clientMessageId`의 같은 시도를 다른 요청이 다른 Chat replica에서 접수 중일 수 있기 때문이다.

- 그 시도를 고른 요청은 `accepted`를 기록하지 못한 모든 경로(비-200, `ChatStreamUnavailable`, accepted 전 프로토콜 오류, accepted 전 클라이언트 끊김, 시도를 고른 뒤 POST 전에 난 오류)에서 Chat `POST /internal/generations:fence`로 그 시도(`targetAttempt`)를 확정한다. Chat은 이미 접수된 시도는 바꾸지 않고 돌려주고, 아니면 retryable `GENERATION_NOT_ADMITTED`로 닫는다. 결과는 기존 `persist_terminal_attempt` 경로로 턴에 묶는다. 공개 오류 응답은 바꾸지 않는다.
- 정기 확인은 열린 run에서 첫 시도의 404, 그리고 재시도 대기 턴이 옛 실패만 보이는 경우에 같은 fence를 지문(`userMessageFingerprint`)으로 부른다. 시간 짐작으로 닫지 않는다. 닫힌 run의 404는 기존 퇴역 경로가 맡는다.
- fence 전송이 실패하면 턴은 `pending`으로 남고 다음 정기 확인이 같은 시도를 다시 fence한다. `GENERATION_NOT_ADMITTED`는 다른 retryable 실패와 같아서 사용자 재시도는 다음 시도(N+1)로 나간다.
- fence로 만든 job은 원문을 몰라 `userMessage`가 `""`다. 단건 결과의 메시지 대조는 `userMessageFingerprint`가 있으면 그것으로 한다.
- Chat fence 경로와 migration `0029_generation_text_fingerprint`가 모든 Chat replica에 배포된 뒤에 이 API를 배포한다.

시도를 보내는 요청이 그 턴의 reconcile claim을 쥔다. 턴을 정기 확인에 보이게 하는 commit(첫 run 연결 `bind_admitted_run`, 재시도 표시 `mark_retry_submitted`, 기존 pending 턴의 재전송은 `_prepare_dispatch`)이 요청의 토큰으로 claim과 lease(`reconcile_schedule.lease_seconds()`, 정기 확인 lease와 같은 값)를 함께 잡는다. 정기 확인·대상 확인·event-driven 복구·marker 복구는 모두 살아 있는 claim을 건너뛰므로, POST가 Chat에 닿기 전에 다른 주인이 그 시도를 fence해 정상 메시지를 실패시키지 못한다. `accepted` 기록과 종단 반영은 claim을 푼다. `accepted` 없이 끝난 요청은 fence를 시도한 뒤 결과와 상관없이 자기 토큰일 때만 claim을 돌려준다(취소·POST 전 실패 포함). 돌려주지 못하고 프로세스가 죽으면 lease가 끝난 뒤 정기 확인이 fence한다. 다른 주인이 살아 있는 claim을 쥔 pending 턴에는 같은 시도를 두 번 보내지 않고 `409 GENERATION_IN_PROGRESS`(retryable)로 답한다. event-driven 복구의 열린 run 경로도 같은 판정(`fence_if_unacknowledged`)을 쓴다.

# Must Preserve

- **엔진은 "그 사용자는 자격이 없다"를 말하지 않는다.** 거절은 "내가 그 상태를 만들 수 없다"일 때만이다.
- **chat-svc는 편성 배열의 위치를 읽지 않는다.** 편성 검증은 발행·테스트의 몫이다.
- **api-svc는 엔진 계량을 갖지 않는다.** 4축 원점수·novelty decay·assessor 규칙 버전은 chat-svc에 남는다.
- **FREE_CHAT의 판별자는 `turn_limit`의 부재 하나다.** `mode`로 런타임을 분기하지 않는다.
- 진행 상태와 원장이 어긋나면 **run 원장이 이긴다.**
- `character_chapter`의 쓰기 주체는 **슬롯을 만드는 seed**와 **내용을 동기화하는 backoffice** 둘이고, 그 축은 겹치지 않는다. 늘리려면 축부터 정한다.
- **`character_chapter` 모델 정의는 api-svc와 backoffice 두 트리에 동시에 반영한다.** backoffice는 스키마를 소유하지 않는다.
- 미완료 참조의 404는 원격 run 닫힘과 새 누락 조회를 함께 확인하기 전에는 완료나 퇴역으로 바꾸지 않는다.
- 열린 run의 접수 안 된 시도는 Chat fence 결과로만 닫는다. 응답 코드나 경과 시간으로 닫지 않는다.
- 같은 `client_message_id`의 진행 중·완료 재조회는 새 pair 용량을 소비하지 않으며, 실패 재제출과 새 ID만 미완료 예산을 사용한다.
- 복구 결과는 현재 claim token과 generation 신원이 모두 일치할 때만 반영한다.

# Reconsider When

- 진행을 run 없이 부여해야 하는 운영 요구가 실제로 생길 때 — 전사 없이 여는 경로가 필요해진다.
- 한 캐릭터의 게이트 챕터 수가 캐릭터마다 달라지거나 분기 편성이 생길 때 — §5의 "위치를 읽지 않는다"가 다시 검토 대상이 된다.
- 관계가 내려갈 수 있게 될 때 — sticky PASS 가정이 깨진다.
- chat-svc가 여러 제품에 서빙하게 될 때 — §1의 경계선을 더 밀어야 할 수 있다.

# Related Code And Documents

- api-svc 정산: `app/services/conversation/finalization.py`, `app/services/conversation/finalization_worker.py`, `app/models/chatting/call_finalization_intent.py`, `app/models/chatting/chat_run_finalization.py`, `alembic/versions/059_durable_call_finalization.py`를 참조한다.
- [Durable finalization design](../../docs/superpowers/specs/2026-09-07-durable-finalization-design.md)은 이 변경의 범위와 검증 조건을 기록한다.

- api-svc: `app/services/character/availability.py`, `app/services/character/chat_svc.py`, `app/services/chat_stream/context.py`, `app/models/character/character_chapter.py`, `alembic/versions/052_character_chapter_mode.py`, `scripts/seed.py`, `data/seed/content.json`
- chat-svc는 `src/relationship_quest_chat/application/run_query.py`, `adapters/http/app.py`, `domain/chapter/transcript.py`에서 원본 조회와 생성 결과를 제공한다. 전용 `terminal_delivery_worker/`와 `adapters/outbound/api_svc.py`는 제거한다.
- api-svc의 참조 이력은 `app/services/chat_stream/retrieval.py`, `app/services/chat_stream/persistence.py`, `alembic/versions/061_chat_history_references.py`를 참조한다.
- api-svc의 영속 참조 스케줄과 pair 상한은 `app/services/chat_stream/reconcile_schedule.py`, `app/services/chat_stream/ledger.py`, `app/models/chatting/chat_stream_turn.py`, `alembic/versions/065_turn_reconcile_schedule.py` 및 [API Capacity Runtime](../../docs/api-capacity.md)을 참조한다.
- [ADR-0015](ADR-0015-relationship-stage-progression.md) — 이 문서가 대체한다. [ADR-0008](ADR-0008-character-chat-port.md) — chat-svc 위임 포트. [ADR-0016](ADR-0016-clip-stage-sets.md) — 단계별 클립 세트가 이 진행 값을 읽는다.
- 정정 대상: chat-svc `docs/superpowers/specs/2026-08-31-character-chapter-uid-canonical-identity-design.md` §12("여자친구인 캐릭터"의 정본을 journey로 서술) — 이 ADR이 대체한다.

# Chat-Owned Lifecycle Execution (2026-09-09 Amendment)

[승인된 내부 개선](../raw/2026-09-09-chat-owned-lifecycle-execution.md)에 따라 API는 통화·권한·관계 진행의 소유권과 공개 계약을 유지하고, Chat은 승인된 run 종료 명령을 영속적으로 실행한다. 세션 생성은 기존 통화별 요청·멱등키를 그대로 사용한다. 별도 배포 worker나 메시지 브로커는 추가하지 않는다.

## Command And Completion

API는 `chat_run_finalization`에 run별 고정 operation ID와 요청을 먼저 저장하고 `POST /v1/runs/{run_id}/lifecycle`로 전달한다. `FINALIZE` 또는 `CLOSE_WITHOUT_SETTLEMENT`의 접수 202는 정산 완료를 뜻하지 않는다. 새 입력은 차단하되 이미 접수한 생성은 확정 또는 lease 만료 복구까지 마친다. 그 뒤 cutoff를 고정하고 연속 평가 커서가 도달할 때까지 DB에서 대기하므로 API의 실행 슬롯과 HTTP 연결을 평가 대기 동안 점유하지 않는다.

Chat은 run의 최종 상태와 대화 본문이 없는 완료 결과를 같은 트랜잭션에 저장한다. API는 제한된 `claim`으로 받은 결과의 operation·회원·run·캐릭터·단계·버전·digest를 검증하고 기존 원장·관계 진행·통화 종료를 멱등 반영한다. 중복 방지 digest와 ACK 재시도 의도도 그 트랜잭션에 함께 저장한다. API가 커밋 직후 종료되면 재전달된 결과의 사업 효과를 반복하지 않고 ACK만 재시도한다. 만료된 lease token은 새 claim을 ACK할 수 없다.

API 정책이 턴 소진을 확인한 뒤 명시적 FINALIZE를 보내는 동작은 유지한다. Chat 자체의 턴 소진만으로 정산을 승인하지 않으며, 명령 승인을 USER_END로만 제한하지도 않는다. 완료 결과를 반영하기 전에는 이미 접수된 생성 참조의 복구를 마친다. 공개 `/end`의 200은 통화 종료와 필요한 이력·정산 반영이 완료됐다는 기존 의미를 유지한다. 이미 승인된 CLOSE 명령의 검증된 finite ABANDONED 완료가 먼저 확정됐다면, 뒤늦은 종료 요청은 새 판정을 만들지 않고 settlement가 없는 확정 종료를 반환한다. 이 경우도 통화 종료 마커는 한 번만 기록한다. 단순 close 의도나 구버전의 미검증 ABANDONED 표시는 이 예외의 근거가 될 수 없다.

## Finite Resources And Recovery

상태 확인은 `GET /v1/runs/{run_id}/lifecycle-status`의 작은 고정 응답을 사용한다. 전체 대화 이력을 읽지 않는다. Chat의 내부 명령·상태·완료 경로는 기존 DB pool과 유한 실행기에서 처리하며, 요청 64KiB·완료 결과 16KiB·claim 응답 384KiB·claim 묶음 20개로 제한한다. 완료 lease는 120초이며 전역 순번 커서를 사용하지 않으므로 늦게 커밋한 결과를 건너뛰지 않는다.

검증된 완료를 받은 API가 아직 복구 중인 생성 참조 때문에 `GENERATION_PENDING`을 영속화하면, 로컬 lease 해제와 무효과 상태를 다시 확인한 뒤 `POST /internal/lifecycle-completions:release`로 동일 token·version·digest를 반환한다. Chat은 현재의 만료 전 token과 정확히 일치할 때만 완료 claim을 해제하고 기존 `available_at`에 1초 지연을 기록한다. 따라서 정상적인 부분 복구는 120초 장애 lease를 기다리지 않고 이미 준비된 다른 완료 뒤에서 다시 전달된다. release 응답 유실은 ACK로 취급하지 않으며, API 취소·예외·신원 불일치·이미 반영된 결과는 release하지 않아 기존 crash 복구 경계를 유지한다.

일시적 실행 실패는 재시도 시각과 오류 코드를 영속화하며 입력 차단을 해제하지 않는다. 미ACK 결과는 복구를 위해 유지하고, 미ACK 명령이 10,000개에 도달하면 새 명령 접수를 제한한다. 동일 명령 재조회와 기존 작업의 실행·claim·ACK는 계속 허용한다. ACK 후 운영용 결과 본문과 API 요청은 압축하고, 늦은 재시도가 중복 효과를 만들지 않도록 최소 식별자는 보존한다. 대화 원문은 Chat의 정본 보존 정책을 따른다.

API의 결과 반영 잠금 순서는 회원·캐릭터 → 통화 → 통화 의도 → run이다. Chat은 aggregate → run → command 순서를 지키며, generation job이나 projector 잠금을 run 잠금 아래에서 새로 획득하지 않는다. API의 완료 소비자 수는 `call_finalization_concurrency`와 같은 고정값이며 각 소비자는 한 번에 결과 하나만 claim한다. 일반 정산 작업과 완료 소비자는 동일한 실행 budget을 공유하므로 소비자 수만큼 새 permit을 만들지 않는다. 프로세스 메모리의 완료 작업 등록은 실제 작업이 끝난 뒤 제거한다. HTTP 관찰자 취소가 실행 중 DB 작업의 자원 소유권을 먼저 해제할 수 없다.

## History And Rollout

이력 페이지는 정확한 원본 참조를 최대 20개씩 묶어 조회한다. 최대 100개 참조·5개 순차 요청·페이지 전체 5초 예산을 적용한다. run 연결을 기다리는 준비 단계와 실제 SSE의 슬롯 수명도 분리하며 총 요청 소유자 상한은 유지한다.

API migration `070_chat_lifecycle_commands`와 Chat migration `0014_lifecycle_commands`를 먼저 적용하고 새 Chat 내부 계약을 준비한 뒤 `CHAT_HISTORY_BATCH_ENABLED`와 `CHAT_LIFECYCLE_COMMANDS_ENABLED`를 활성화한다. Chat의 신규 명령 접수 설정은 `RQC_LIFECYCLE_COMMANDS_ENABLED`다. 기본값은 모두 비활성이다. 새 명령을 처음 활성화하기 전에 모든 API replica를 dispatched 작업과 완료 소비를 이해하는 호환 버전으로 갱신한다. 구 API worker와 새 접수 명령이 겹치게 운영하지 않는다. 이미 접수한 작업이 있으면 설정을 꺼도 호환 API 소비자와 Chat 실행기를 유지해야 한다. 미ACK 명령이 남은 schema downgrade는 거절한다. 원격 최종 반영은 사용자의 확인 이후 별도로 수행한다.

실제 PostgreSQL 경합·장애 검증과 동일 자원 예산의 부하 검증을 구분한다. 작은 RSS 증가만으로 다른 필수 검증을 중단하지 않으며, 동시 통화 1,000명의 일관된 경험은 해당 부하 시험 결과로 판정한다. 실제 iOS·음성 provider·원격 환경의 검증을 로컬 결과로 대체하지 않는다.

## Process Role Ownership

동시성 재설계의 `API_PROCESS_ROLE`은 `http`, `control`, `combined`를 제공하며 기본값은 로컬 호환용 `combined`다. `http`는 요청·SSE와 bounded DB 관찰자만 맡고, `control`은 durable 정산·완료·receipt·생성 복구 소비를 맡는다. control의 HTTP 표면은 health 경로로 제한한다. 따라서 HTTP replica 증설은 control poller를 늘리지 않는다. 관찰자를 제거하면 다른 프로세스가 처리 중인 create/end 요청이 즉시 반환될 수 있으므로 HTTP 역할에도 관찰 수명은 유지한다.

이 구분은 위의 완료 정합성과 end 200 조건을 변경하지 않는다. 정상 receipt 반영은 정본 event를 로컬 transaction에 반영한 뒤 정확한 ACK를 보내며, 누락 복구도 동일한 반영 경로를 사용한다. 이미 접수한 작업은 신규 접수 flag를 꺼도 끝까지 소비·ACK해야 한다. rollback 시 control 또는 combined의 처리 용량을 먼저 확보한다. control/combined replica 수에 따른 전체 실행 슬롯·DB·HTTP 연결 예산은 fleet 검증 대상이며, 역할 설정만으로 전역 상한을 보장한다고 해석하지 않는다. 세부 운영 설정과 검증 범위는 [API Capacity](../../docs/api-capacity.md)의 Process Roles를 따른다.
