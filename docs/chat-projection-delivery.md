# Chat projection delivery

## 목적과 정본

chat-svc는 generation 실행과 terminal outbox의 정본이다. api-svc는 사용자·캐릭터·대화방
원장을 소유하고, chat-svc가 확정한 terminal event를 `ChattingHistory` projection으로
반영한다. 실시간 응답은 chat-svc의 inline SSE가 담당한다. result-delivery worker는 사용자
응답 경로에 들어가지 않으며, 이미 커밋된 결과를 복구 가능하게 전달하는 역할만 갖는다.

```text
chat-svc inline generation
  -> terminal event + terminal_delivery_jobs (one transaction)
  -> turn-result-delivery-worker (per-user ordered claim)
  -> POST /internal/chat-stream/turns/terminal
  -> api-svc ChatStreamTurn + ChattingHistory (one locked transaction)
```

## 내부 endpoint 계약

`POST /internal/chat-stream/turns/terminal`은 internal token을 요구한다. 요청 identity는
`clientMessageId`, `runId`, `generationJobId`, `generationAttempt`, `eventId`와
`executionMode`로 구성된다. `occurredAt`은 optional offset-aware ISO-8601이며, 누락되면
api-svc 수신 시각을 사용한다. offset 없는 값은 persistence 전에 422로 거절한다.

성공 outcome은 다음 세 가지다.

- `new`: 동일 terminal event를 처음 반영했다.
- `replay`: 동일 terminal `eventId`를 다시 받았으며 완전한 no-op으로 처리했다.
- `obsolete`: 더 최신 attempt가 이미 존재해 과거 결과를 부작용 없이 승인했다.

같은 attempt에서 run/job/mode/event identity가 다르거나 허용되지 않은 attempt jump이면
HTTP 409와 `detail.code=GENERATION_IDENTITY_CONFLICT`를 반환한다. 이는 obsolete가 아니며
history, finalize, terminal log와 ledger mutation을 만들지 않는다.

attempt binding, terminal validation, history insert와 terminal ledger 전이는 하나의 row lock과
트랜잭션에서 수행한다. malformed retry가 attempt만 앞당기거나, 동시 retry가 classification과
persistence 사이를 추월할 수 없다.

## 사건 순서와 pagination

`ChattingHistory.occurred_at`은 사건이 확정된 시각이다. legacy row는 nullable이며 읽기 시
`created_at`으로 fallback한다. 대화 목록과 마지막 메시지는 다음 logical key를 사용한다.

```text
(COALESCE(occurred_at, created_at), id)
```

compound cursor는 이 timestamp와 row ID를 함께 담는다. api-svc는 cursor ID가 양의 signed
BIGINT 범위인지, 요청 room의 실제 row인지, payload timestamp가 그 row의 logical time과
일치하는지 검증한다. 배포 전에 발급된 ID-only cursor는 호환을 위해 계속 허용한다.

`last_chatting_id`는 room lock 아래 같은 logical key를 비교해 앞으로만 이동한다. 늦게 도착한
과거 event나 replay가 포인터를 되감지 않는다.

## 배포 순서

다음 아홉 단계는 하나의 배포 절차다. 순서를 바꾸거나 api-svc와 chat-svc의 migration 및
application을 한 번에 배포하지 않는다.

1. api-svc의 `052_chatting_history_occurred_at` migration을 적용하고 Alembic head가 하나인지
   확인한다. nullable `occurred_at`과 legacy fallback은 구 application과 호환된다.
2. `POST /internal/chat-stream/turns/terminal`의 `new`/`replay`/`obsolete` 및 구조화된
   `GENERATION_IDENTITY_CONFLICT` 계약을 포함한 api-svc application을 배포한다.
3. 검증된 chat-svc git SHA로 image를 한 번만 build/push하고 immutable digest를 기록한다.
4. 기존 legacy terminal-delivery process가 있으면 새 claim을 차단하고 `RUNNING`이 0이 될
   때까지 drain한다. 이어서 아래의 pre-infra RunTask 절차로 같은 digest의 image에서
   `0003_ordered_terminal_delivery` migration을 적용한다. 구 worker는 migration 이후의
   사용자별 `RUNNING` unique index와 호환되지 않으므로 이 순서를 바꿀 수 없다.
5. 같은 digest를 `chat_image_digest`로 전달해 infra를 apply한다. private API DNS/token과
   `chat-turn-result-delivery` ECS service가 desired 0으로 이 단계에서 생성되어야 한다.
   7단계 검증 전에는 worker task를 기동하지 않는다.
6. Terraform output을 deployments inventory에 sync한다. required
   `turn-result-delivery-worker` mapping이 비어 있거나 ECS service가 `ACTIVE`가 아니면
   배포를 중단한다.
7. 서비스 CI가 생성한 deployment manifest가 3단계의 같은 digest와 현재 역할인 `api`,
   `assessment-worker`, `turn-result-delivery-worker`를 모두 포함하는지 확인한다. 이 조건을
   만족한 manifest로 세 역할을 배포하고 두 worker를 inventory의 steady-state desired count로
   기동한다. production에서는 별도 generation role을 기동하지 않는다.
8. 아래 queue invariant와 unresolved age를 확인하고, obsolete, identity conflict,
   projection latency, lease recovery 및 duplicate history를 관찰한다. `DEAD`가 baseline보다
   증가하거나 unresolved age가 5분을 넘으면 traffic 확대를 중단한다.
9. 안정화 이후 stale presentation ECS service가 제거되었고 실행 중인 task도 없는지
   확인한다.

### Pre-infra chat migration RunTask

일반 `scripts/deploy.sh`는 manifest의 모든 required 역할 매핑을 먼저 검증한 뒤 migration을
실행한다. 따라서 새 delivery service를 만드는 infra apply보다 앞선 4단계를 일반 전체 배포
명령으로 수행할 수 없다. 다음 절차는 deployments 저장소의 기존 helper를 직접 사용해 현재
chat API ECS service의 task definition과 network configuration을 빌리고, manifest의 immutable
image만 교체한 one-shot task를 실행한다.

실행 전에 deployments 저장소를 승인된 revision으로 checkout하고 `ENV_REPO_DIR`가 대상 환경의
env 저장소를 가리키는지 확인한다. 운영 역할의 정본에는 과거 terminal-delivery service가
없었으므로 기본값을 추측하지 않는다. 수동 또는 임시 배포 이력에서 구 delivery process가
확인된 경우에만 `LEGACY_TERMINAL_DELIVERY_SERVICE`를 그 실제 ECS service 이름으로 지정한다.

```bash
set -euo pipefail

DEPLOYMENTS_ROOT="${DEPLOYMENTS_ROOT:?deployments 저장소의 절대 경로를 지정해야 한다}"
export ENVIRONMENT="${ENVIRONMENT:?dev 또는 prod를 지정해야 한다}"
export SERVICE="chat-svc"
EXPECTED_CHAT_IMAGE_REF="${EXPECTED_CHAT_IMAGE_REF:?3단계에서 기록한 image@sha256 digest가 필요하다}"
cd "$DEPLOYMENTS_ROOT"

# shellcheck source=scripts/lib.sh
source scripts/lib.sh

export AWS_DEFAULT_REGION
AWS_DEFAULT_REGION="$(require "$(env_get "$ENVIRONMENT" .region)" "region")"
CLUSTER="$(require "$(env_get "$ENVIRONMENT" .cluster)" "cluster")"
CHAT_API_SERVICE="$(require \
  "$(env_get "$ENVIRONMENT" '.services."chat-svc".roles.api.ecs_service')" \
  "chat-svc/api ecs_service")"
service_exists "$CLUSTER" "$CHAT_API_SERVICE" \
  || die "기존 chat API ECS service가 ACTIVE가 아니다: $CHAT_API_SERVICE"

IMAGE_REPOSITORY="$(require \
  "$(manifest_get "$ENVIRONMENT" "$SERVICE" .image.repository)" \
  "chat-svc image.repository")"
IMAGE_DIGEST="$(require \
  "$(manifest_get "$ENVIRONMENT" "$SERVICE" .image.digest)" \
  "chat-svc image.digest")"
case "$IMAGE_DIGEST" in
  sha256:*) ;;
  *) die "immutable sha256 digest가 아니다: $IMAGE_DIGEST" ;;
esac
IMAGE_REF="${IMAGE_REPOSITORY}@${IMAGE_DIGEST}"
[ "$IMAGE_REF" = "$EXPECTED_CHAT_IMAGE_REF" ] \
  || die "manifest image가 3단계에서 승인한 digest와 다르다: $IMAGE_REF"

LEGACY_TERMINAL_DELIVERY_SERVICE="${LEGACY_TERMINAL_DELIVERY_SERVICE:-}"
if [ -n "$LEGACY_TERMINAL_DELIVERY_SERVICE" ]; then
  service_exists "$CLUSTER" "$LEGACY_TERMINAL_DELIVERY_SERVICE" \
    || die "지정한 legacy terminal-delivery ECS service가 ACTIVE가 아니다"
  aws ecs update-service \
    --cluster "$CLUSTER" \
    --service "$LEGACY_TERMINAL_DELIVERY_SERVICE" \
    --desired-count 0 >/dev/null
  aws ecs wait services-stable \
    --cluster "$CLUSTER" \
    --services "$LEGACY_TERMINAL_DELIVERY_SERVICE"
  aws ecs describe-services \
    --cluster "$CLUSTER" \
    --services "$LEGACY_TERMINAL_DELIVERY_SERVICE" \
    --query 'services[0].{desired:desiredCount,running:runningCount}' \
    --output json \
    | jq -e '.desired == 0 and .running == 0' >/dev/null \
    || die "legacy terminal-delivery service drain이 끝나지 않았다"
fi

sync_env_to_ssm "$ENVIRONMENT" "chat-svc"
API_TASK_DEFINITION="$(aws ecs describe-services \
  --cluster "$CLUSTER" \
  --services "$CHAT_API_SERVICE" \
  --query 'services[0].taskDefinition' \
  --output text)"
API_TASK_DEFINITION="$(require "$API_TASK_DEFINITION" "chat API task definition")"
CONTAINER_NAME="$(aws ecs describe-task-definition \
  --task-definition "$API_TASK_DEFINITION" \
  --query 'taskDefinition.containerDefinitions[0].name' \
  --output text)"
CONTAINER_NAME="$(require "$CONTAINER_NAME" "chat API container name")"

LEGACY_TASKS=()
RUNNING_TASK_ARNS="$(aws ecs list-tasks \
  --cluster "$CLUSTER" --desired-status RUNNING \
  --query 'taskArns[]' --output text)"
for task_arn in $RUNNING_TASK_ARNS; do
  [ -n "$task_arn" ] && [ "$task_arn" != None ] || continue
  task_json="$(aws ecs describe-tasks \
    --cluster "$CLUSTER" --tasks "$task_arn" --output json)"
  task_definition="$(jq -r '.tasks[0].taskDefinitionArn // empty' <<<"$task_json")"
  override_command="$(jq -r \
    '[.tasks[0].overrides.containerOverrides[]?.command[]?] | join(" ")' \
    <<<"$task_json")"
  declared_command="$(aws ecs describe-task-definition \
    --task-definition "$task_definition" \
    --query 'taskDefinition.containerDefinitions[0].command' --output text)"
  case "$override_command $declared_command" in
    *relationship-quest-terminal-delivery-worker* | \
    *relationship-quest-turn-result-delivery-worker*) LEGACY_TASKS+=("$task_arn") ;;
  esac
done
[ "${#LEGACY_TASKS[@]}" -eq 0 ] \
  || die "migration 전에 실행 중인 terminal-delivery task를 모두 중지해야 한다: ${LEGACY_TASKS[*]}"

MIGRATION_TASK_DEFINITION="$(register_task_definition \
  "$API_TASK_DEFINITION" "$IMAGE_REF" "chat-svc")"
NETWORK_CONFIG="$(network_config_of "$CLUSTER" "$CHAT_API_SERVICE")"
REGISTERED_IMAGE="$(aws ecs describe-task-definition \
  --task-definition "$MIGRATION_TASK_DEFINITION" \
  --query 'taskDefinition.containerDefinitions[0].image' \
  --output text)"
[ "$REGISTERED_IMAGE" = "$IMAGE_REF" ] \
  || die "migration task image가 manifest digest와 다르다: $REGISTERED_IMAGE"

# run_task_and_wait는 task 종료를 기다린 뒤 container exit code가 0이 아니면 중단한다.
run_task_and_wait \
  "$CLUSTER" "$MIGRATION_TASK_DEFINITION" "$CONTAINER_NAME" "$NETWORK_CONFIG" \
  alembic upgrade head
run_task_and_wait \
  "$CLUSTER" "$MIGRATION_TASK_DEFINITION" "$CONTAINER_NAME" "$NETWORK_CONFIG" \
  python -c 'import subprocess, sys; expected="0003_ordered_terminal_delivery"; revisions=lambda command: [line.split()[0] for line in subprocess.check_output(["alembic", command], text=True).splitlines() if line.strip()]; current=revisions("current"); heads=revisions("heads"); ok=current == [expected] and heads == [expected]; print({"current": current, "heads": heads}); sys.exit(0 if ok else 1)'
```

첫 RunTask가 exit 0으로 종료되고 두 번째 검증 RunTask도 exit 0으로 종료되어야만 5단계로
진행한다. migration task definition의 image가 기록한 `IMAGE_REF`와 정확히 같은지도 AWS에서
다시 확인한다. CI-generated manifest가 아직 새 digest와 역할 계약을 포함하지 않는다면 전체
`deploy.sh`를 실행하지 않는다.

infra apply와 inventory sync가 끝난 뒤 7단계로 넘어가기 전에 별도 shell에서 다음 검사를
실행한다. `EXPECTED_CHAT_IMAGE_REF`에는 3단계에서 기록한 값을 그대로 넣는다.

```bash
set -euo pipefail

DEPLOYMENTS_ROOT="${DEPLOYMENTS_ROOT:?deployments 저장소의 절대 경로를 지정해야 한다}"
export ENVIRONMENT="${ENVIRONMENT:?dev 또는 prod를 지정해야 한다}"
export SERVICE="chat-svc"
EXPECTED_CHAT_IMAGE_REF="${EXPECTED_CHAT_IMAGE_REF:?3단계에서 기록한 image@sha256 digest가 필요하다}"
cd "$DEPLOYMENTS_ROOT"
source scripts/lib.sh

MANIFEST_IMAGE_REF="$(require \
  "$(manifest_get "$ENVIRONMENT" "$SERVICE" .image.repository)" \
  "chat-svc image.repository")@$(require \
  "$(manifest_get "$ENVIRONMENT" "$SERVICE" .image.digest)" \
  "chat-svc image.digest")"
[ "$MANIFEST_IMAGE_REF" = "$EXPECTED_CHAT_IMAGE_REF" ] \
  || die "CI-generated manifest가 승인된 chat image digest를 가리키지 않는다"

for role in api assessment-worker turn-result-delivery-worker; do
  ROLE="$role" yq -e \
    '.deploy.roles | any_c(.name == strenv(ROLE))' \
    "deployments/$ENVIRONMENT/chat-svc.yaml" >/dev/null \
    || die "CI-generated manifest에 현재 필수 역할이 없다: $role"
  ecs_service="$(env_get \
    "$ENVIRONMENT" ".services.\"chat-svc\".roles.\"$role\".ecs_service")"
  ecs_service="$(require "$ecs_service" "chat-svc/$role ECS mapping")"
done

for worker_role in assessment-worker turn-result-delivery-worker; do
  WORKER_ROLE="$worker_role" yq -e \
    '.deploy.roles | any_c(.name == strenv(WORKER_ROLE) and .replace == "drain" and .env_profile == null)' \
    "deployments/$ENVIRONMENT/chat-svc.yaml" >/dev/null \
    || die "CI-generated manifest의 worker가 profileless drain 계약과 다르다: $worker_role"
done

for forbidden_role in presentation-worker generation-worker; do
  FORBIDDEN_ROLE="$forbidden_role" yq -e \
    '.deploy.roles | all_c(.name != strenv(FORBIDDEN_ROLE))' \
    "deployments/$ENVIRONMENT/chat-svc.yaml" >/dev/null \
    || die "CI-generated production manifest에 제거 대상 역할이 남아 있다: $forbidden_role"
done
```

### Queue와 projection 검증

chat-svc DB에서 다음 query를 실행한다.

```sql
SELECT user_id, count(*)
FROM runtime.terminal_delivery_jobs
WHERE status = 'RUNNING'
GROUP BY user_id
HAVING count(*) > 1;

SELECT status, count(*)
FROM runtime.terminal_delivery_jobs
GROUP BY status
ORDER BY status;

SELECT EXTRACT(
  EPOCH FROM clock_timestamp() - MIN(created_at)
) AS oldest_unresolved_age_seconds
FROM runtime.terminal_delivery_jobs
WHERE status IN ('PENDING', 'RUNNING', 'FAILED');

SELECT count(*) AS dead_count
FROM runtime.terminal_delivery_jobs
WHERE status = 'DEAD';
```

첫 query는 항상 0행이어야 한다. 상태별 집계는 운영 감사 자료이며 queue snapshot telemetry와
전체 값이 일치한다고 판단하지 않는다. snapshot의 `pending`은 `PENDING` 건수와,
`oldestPendingSeconds`는 세 번째 query와 각각 비교한다. `readyLanes`와 `activeLanes`는
사용자별 lane head를 계산한 telemetry이므로 단순 상태별 집계와 비교하지 않는다. `DEAD`는
배포 직전 기록한 baseline 및 dead-letter event와 별도로 비교하며, 배포 이후 증가해서는 안
된다.

## rollback과 운영 확인

schema downgrade는 application rollback 동작이 아니며 이 절차에서는 절대로 실행하지 않는다.
`occurred_at` column과 chat-svc outbox migration을 유지한 채 다음 순서로 복귀한다.

1. turn-result-delivery worker의 desired count를 0으로 내려 새 claim을 차단한다.
2. 이미 claim된 `RUNNING` row가 0건이 되거나 lease가 만료되어 `PENDING`으로 회수된 상태를
   안전 경계로 정의한다. 이 경계에 도달하기 전에는 구 worker를 기동하지 않는다.
3. 안전 경계에서 검증된 이전 application image로 복귀한다. nullable occurrence와 optional
   request field가 혼합 배포를 허용한다.
4. 복귀 후 사용자별 `RUNNING` invariant, unresolved age 및 `DEAD` baseline을 다시 확인한다.
   동일 terminal `eventId`를 재전송하기 전후의 `ChattingHistory` 행 수와 terminal ledger를
   비교해 duplicate history가 생성되지 않는지도 다시 검증한다.
5. 원인과 payload를 확인하고 수정한 `DEAD` row만 운영 승인을 거쳐 `PENDING`으로 되돌려
   replay한다. 원인이 해결되지 않았거나 검증되지 않은 `DEAD` row는 일괄 replay하지 않는다.

운영 중에는 같은 사용자의 `RUNNING` outbox가 둘 이상인지, queue oldest age가 5분을
넘는지, `DEAD`와 lease recovery가 증가하는지 확인한다. 동일 terminal event의 replay는
history 수와 ledger timestamp를 바꾸지 않아야 한다. staging 복구 시험에서는 같은 사용자의
두 턴과 다른 사용자의 한 턴을 겹쳐 보내고 api-svc를 일시 중지해 user lane 격리, 논리 순서,
history 단일 생성과 최신 pointer를 확인한다. 시험 종료 시 의도한 모든 outbox row가
`DONE`이어야 하며, 시험 전 baseline과 비교해 새로운 `DEAD` row가 없어야 한다.
