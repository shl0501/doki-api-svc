---
schema_version: "llmwiki-1.0"
id: "RAW-DEPLOY-ROLES-MANIFEST-20260831-001"
type: "raw"
title: "Deploy roles manifest contract (deploy/roles.yaml)"
description: "태스크 정의 소유권을 Terraform에서 CD로 옮기는 크로스레포 경계 재설정에서 api-svc가 갖게 된 배포 계약 파일의 결정 근거"
status: "archived"
source_layer: "raw"
event_type: "decision"
sensitivity: "normal"
synthesis_status: "pending"
owners:
  - "johnhuh619"
tags:
  - "llmwiki"
  - "raw"
  - "deployment"
  - "ci"
related_docs: []
verification: "corroborated"
created_at: "2026-08-31"
updated_at: "2026-08-31"
ingested_into: []
---
# Deploy roles manifest contract (deploy/roles.yaml)

이 문서는 아직 wiki에 합성되지 않은 원문 근거다.

## Raw Input

2026-08-31 크로스레포 경계 재설정(사용자 결정): ECS 태스크 정의의 정본을 Terraform에서
CD(deployments 레포)로 옮겼다. Terraform은 서비스 껍데기·IAM·SG·로그 그룹만 소유하고
인프라 값을 SSM `infra/<ecs_service>` JSON으로 게시하며, CD가 태스크 정의를 처음부터
렌더링한다. 각 서비스 레포는 자기 배포 계약을 `deploy/roles.yaml`(역할·command·순서·교체
전략)로 선언하고, CI가 이미지 digest와 같은 커밋에서 base64(`client_payload[roles_b64]`)로
deployments 레포에 전달한다 — receive 워크플로가 검증 후 manifest의 `.deploy` 블록으로
저장한다.

api-svc의 몫:

- `deploy/roles.yaml` 신설 — jobs: `migrate`(`alembic upgrade head`), roles: `api`
  (port 8000, command 생략 = 이미지 CMD인 uvicorn, replace: rolling). cpu/memory는 적지
  않는다(사이징은 Terraform infra export가 정본).
- `.github/workflows/ci.yml` 배포 후보 알림에 `roles_b64` 필드 1개 추가.

결정 이유: 태스크 정의는 릴리스마다 바뀌는 값(이미지·command·env 키)이라 변경 리듬이
배포에 속하고, 종전의 "Terraform 리비전 복사 + jq 수술" 방식은 한 객체에 세 주체가 겹쳐
명명 규약으로만 경계가 유지됐다(워커 command 오배선 사고의 뿌리). 역할 명세가 코드와 같은
커밋으로 움직이면 배포 절차 드리프트가 리뷰 가능한 diff가 된다.

## Agent Notes

- event_type: decision (크로스레포 아키텍처 결정의 api-svc 반영분)
- 결정의 전체 맥락과 실행 계획의 정본은 deployments 레포 README의 "태스크 정의 소유권"
  절과 infra 레포 `modules/_base/fargate-service/deploy-export.tf` 주석에 있다.
- api-svc 기존 wiki와의 충돌 없음 — contracts/는 API 라우트 계약만 다루며 배포 토폴로지
  문서는 없었다.
- synthesis target: 배포 계약을 다루는 ADR 또는 runbook이 필요해지면 이 raw를 근거로
  합성한다. api-svc 단독으로는 역할이 하나뿐이라 당장 ADR로 승격할 밀도는 아니다.

## Required Follow-up

- `deploy/roles.yaml` 스키마가 바뀌면(schema: 2 등) 이 raw를 갱신하거나 새 raw로 대체
- deployments 레포의 레거시 배포 경로 삭제(전 서비스 이관 완료) 시점에 synthesis 재검토
