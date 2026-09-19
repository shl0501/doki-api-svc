---
schema_version: "llmwiki-1.0"
id: "RAW-2026-09-19-DEV-METADATA-AFFINITY-CHAIN-DRIFT"
type: "raw"
title: "Dev metadata DB skipped the affinity migration chain"
description: "재배선 전 DAG 사본으로 dev metadata DB 가 공략도 마이그레이션 없이 082 로 stamp 된 사건과 멱등 repair 리비전 083의 근거"
status: "archived"
source_layer: "raw"
event_type: "root_cause"
sensitivity: "normal"
synthesis_status: "pending"
owners:
  - "johnhuh619"
tags:
  - "affinity"
  - "migration"
  - "schema"
  - "deployment"
related_docs:
  - "../../alembic/versions/083_repair_affinity_ledger.py"
  - "../../alembic/versions/080_retire_relationship_axes.py"
  - "../../alembic/versions/081_member_character_affinity.py"
  - "../decisions/ADR-0020-conversation-progression-ownership.md"
verification: "corroborated"
created_at: "2026-09-19"
updated_at: "2026-09-19"
ingested_into: []
---
# Dev metadata DB skipped the affinity migration chain

## Raw Input

- 증상: dev 에서 `member_character` 를 읽는 인증 프로필 경로가 500 으로 계속 터졌고,
  migrate job 재실행으로도 낫지 않았다(`deployments` state 에 같은 리비전이 반복
  기록됐고, `44e2782 chore(dev): rerun api migration job` 으로 동일 이미지의 migrate
  job 을 다시 돌렸다).
- 원인(2026-09-19 metadata DB 실측): `alembic_version = 082_credit_commerce` 인데
  `member_character` 는 옛 4축(`affinity_familiarity`·`trust`·`comfort`·
  `attraction`, `affinity_updated_at`)이 살아 있고 원장 컬럼(`affinity_score` 등
  5개)이 없으며 `chat_run_finalization.affinity_base` 도 남아 있다. 결제 브랜치 커밋
  `e4ba7c2` 시점의 DAG 사본에서는 `080_merge_paid_content_heads` 의 down_revision 이
  `("079_video_chatting_status_check", "056_paid_content_flag")` 였다. 이 DAG 로
  마이그레이션을 돌린 DB 는 `080_retire_relationship_axes`·
  `081_member_character_affinity` 없이 결제 체인만 적용하고 082 로 stamp 된다.
  머지(`08360e5`) 뒤 DAG 가 `("081_member_character_affinity",
  "056_paid_content_flag")` 로 재배선됐지만 head 는 여전히 082 라서 배포 이미지의
  `alembic upgrade head` 는 current == head 라 no-op 였고, 배포된 모델은 원장 컬럼을
  읽으므로 ORM 질의가 전부 UndefinedColumn 으로 실패했다.
- 수리: 멱등 repair 리비전 `083_repair_affinity_ledger`(down_revision =
  `082_credit_commerce`) — 옛 4축·`affinity_updated_at`·`affinity_base` 는
  `IF EXISTS` 로 drop, 원장 컬럼 5개는 `IF NOT EXISTS` 로 add. 정상 체인을 전부
  적용한 DB 에서는 no-op 다. `alembic downgrade` 는 결제 테이블을 지우므로 되돌림
  경로로 쓰지 않는다.
- 검증: metadata DB 에서 수리 SQL 을 트랜잭션 안에서 실행 후 rollback — 원장 컬럼이
  예상 타입·default 로 세워지고 롤백 뒤 원상이 유지됐다. 정확한 마이그레이션 실행
  경로(브랜치 workflow_dispatch 배포 vs 수동 run-task)는 기록이 없어 미확인이며,
  이 설명은 추정을 포함한다.

## Agent Notes

- prod 가 같은 순서(공략도 체인 없는 DAG 사본 먼저 적용)로 돌면 같은 함정에 걸린다.
  083 은 이를 멱등하게 막는다.
- synthesis target: 별도 ADR 불필요 — ADR-0020 의 원장 소유 결정과 같은 수렴점이다.
  `docs/schema.sql` 의 최종 모양은 변하지 않는다.

## Required Follow-up

- dev metadata DB 에 `alembic upgrade head` 적용 후 인증 프로필 500 해소 확인
- prod 배포에 083 포함 여부 확인
