---
schema_version: "llmwiki-1.0"
id: "RAW-SCHEMA-REVIEW-FIXES-20260914-001"
type: "raw"
title: "Schema review fixes: one room per member-character pair, drop member_character.affinity_base, constrain video_chatting.status"
description: "A schema review of api-svc found three storage-level gaps: chatting_room had no uniqueness for (member_id, character_id), member_character.affinity_base duplicated the run baseline that chat_run_finalization already owns, and video_chatting.status was a free string whose value contract lived only in comments"
status: "archived"
source_layer: "raw"
event_type: "review_constraint"
sensitivity: "normal"
synthesis_status: "ingested"
owners:
  - "johnhuh619"
tags:
  - "llmwiki"
  - "raw"
  - "schema"
  - "migration"
  - "invariant"
related_docs:
  - "../decisions/ADR-0003-erd-v2-restructure.md"
  - "../../docs/schema.sql"
  - "../../docs/erd.html"
verification: "corroborated"
created_at: "2026-09-14"
updated_at: "2026-09-14"
ingested_into:
  - "../../docs/schema.sql"
  - "../../docs/erd.html"
---
# Schema review fixes: one room per member-character pair, drop member_character.affinity_base, constrain video_chatting.status

이 문서는 2026-09-14 심층 스키마 리뷰에서 나온 지적 가운데 1·3·4번을 구현한 session의 원문 근거다.
세 변경 모두 저장소가 이미 지키던 규약을 데이터 모델이 강제하게 만드는 것이 목적이며, 변경 내용은
`docs/schema.sql`의 077–079 부록과 `docs/erd.html`에 반영했다.

## Raw Input

리뷰 지적(사용자가 구현을 지시한 범위):

1. **`chatting_room`에 `UNIQUE(member_id, character_id)`가 없다.** 회원·캐릭터당 방 하나라는
   규약은 데이터 모델이 아니라 방을 만드는 두 경로가 자문 잠금(`pg_advisory_xact_lock`)을 먼저
   잡던 순서가 지켜 왔다. 순서가 달라지면 곧바로 중복 방이 열린다.
2. 레거시 동기 엔드포인트(`POST /conversations/{ref}/messages`)에 멱등키가 없다. 사용자가
   이번 범위에서 제외했다.
3. **`member_character.affinity_base`와 이를 읽고 쓰던 `relationship.start_run`·`settle_run`이
   죽은 코드다.** run의 시작 4축 정본은 `chat_run_finalization.affinity_base`(059)이고, 델타를
   내는 곳도 정산 경로 하나뿐이다.
4. **`video_chatting.status`가 자유 문자열이다.** 값 규약(`requested|active|ended|declined`)은
   주석·`docs/schema.sql`·ADR-0015에만 있어 NULL이나 규칙 밖 값이 저장될 수 있다.

통합 시 내린 결정:

- **세 마이그레이션을 별도 head로 두지 않고 076 뒤에 이어 붙인다.** 병렬 작업 중에는 세 리비전이
  각각 `061_chat_history_refs`를 부모로 삼았으므로 head가 넷으로 갈라졌고, `test_clean_rollout_chain`
  의 `_heads()` 단언과 `alembic upgrade head` 자체가 성립하지 않았다. 리비전을 077·078·079로
  재번호해 `076 → 077 → 078 → 079` 한 줄로 만들었다.
- 1번의 중복 방 처리는 **병합**이다. `(member_id, character_id)`별 최소 id 방을 생존자로 남기고,
  `chatting_room.id`를 참조하는 FK 두 곳(`chatting_history`, `chat_stream_turn` — 둘 다
  `ON DELETE CASCADE`)을 생존자로 재지정한 뒤 나머지를 지운다. 재지정 없이 지우면 이력이 함께
  사라진다. 생존자의 `last_chatting_id`는 병합된 이력 중 최신(`COALESCE(occurred_at, created_at) DESC, id DESC`)으로
  다시 계산한다.
- 4번은 백필 → `NOT NULL` → `CHECK` 순서다. 백필 규칙은 타임스탬프가 원천이다
  (`ended_at` → `ended`, `started_at` → `active`, 둘 다 없으면 `requested`). 이미 유효한 값은
  덮지 않는다 — `declined`처럼 타임스탬프로 복원할 수 없는 값이 지워지면 안 된다.

## Agent Notes

- 마이그레이션: `077_chatting_room_pair_unique`, `078_drop_member_affinity_base`,
  `079_video_chatting_status_check`. 077은 postgres에서 `lock_timeout=500ms`·
  `statement_timeout=10s`를 `SET LOCAL`로 건다.
- 1번은 방 생성 경로가 공유하는 `app/services/chatting_room.py`(`get_or_create_room`,
  `get_or_create_member_character`)로 모았다. SAVEPOINT(`begin_nested`)로 감싼 INSERT가
  `IntegrityError`를 내면 재조회해 경합을 흡수한다. 유니크 제약은 저장소가 막고, SAVEPOINT는
  경합 패자가 트랜잭션을 잃지 않게 하는 두 겹의 방어다.
- 4번은 문자열 리터럴을 `VideoChattingStatus`(StrEnum)로 바꾸고 CHECK 조건 문자열을 그 Enum에서
  생성한다. 값 집합을 두 곳에 손으로 적지 않는다.
- 검증: `MIGRATION_TEST_DATABASE_URL`을 붙인 전체 스위트에서 1767 passed, 73 skipped.
  `test_migrated_schema_matches_runtime_metadata`가 마이그레이션 결과와 런타임 메타데이터의
  컬럼·제약·인덱스 일치를 확인한다.

## Accepted Risks

- 077의 병합은 비가역이다. downgrade는 유니크 제약만 떼며, 병합으로 지운 방과 옮겨 담은 이력의
  원래 소속은 복원되지 않는다.
- 077은 재지정 대상 FK 테이블을 `("chatting_history", "chat_stream_turn")`으로 하드코딩한다.
  `chatting_room.id`를 참조하는 새 테이블이 생기면 여기에 함께 추가해야 한다.
- 077의 병합이 큰 중복 집합에서 `statement_timeout` 10초 안에 끝난다는 보장은 없다.
- 경합 회귀 테스트는 실제 동시 트랜잭션이 아니라 monkeypatch로 `IntegrityError`를 주입한다.
- `declined`는 코드가 쓰지 않는 값이다(문서·주석에만 있다). 집합에는 남겼지만 실제 수락·거절
  상태가 붙을지에 대한 결정은 남아 있다.
- 079가 `started_at`만 있는 행을 `active`로 백필한다. 그 행이 실제로 살아 있는 통화라는 보장은
  없으며, 백필 시점에 이미 중단된 통화가 `active`로 남을 수 있다.

## Required Follow-up

- `docs/schema.sql`·`docs/erd.html`은 이번 변경을 077–079 부록으로만 반영했다. 문서 전체를
  런타임 메타데이터에서 재생성하는 작업은 별도다.
