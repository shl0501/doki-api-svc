# Morning Call Backend

모닝콜은 회원·캐릭터별 반복 예약을 PostgreSQL에 보관하고 전용 프로세스가 회차와
기기별 Outbox 작업을 생성한다. 발송과 사용자 수락을 분리하므로 미응답 알림은
통화·LLM 세션을 만들지 않는다. 실제 수락은 기존 통화 이어하기 계약을 따른다.

## API

모든 경로는 `/api/v1` 아래에 있고 회원 Bearer 인증이 필요하다.

| Method | Path | 동작 |
|---|---|---|
| GET | `/me/morning-calls` | 자신의 활성·비활성 예약을 조회한다. |
| PUT | `/characters/{character_id}/morning-call` | 생성·전체 수정한다. 같은 값의 재시도는 버전을 올리지 않는다. |
| DELETE | `/characters/{character_id}/morning-call` | 예약을 비활성화하고 미수락 회차를 취소한다. 반복 호출은 204다. |
| GET | `/morning-calls/{occurrence_id}` | 자신의 회차 상태·수신 및 수락 시각·통화 ID를 조회한다. |
| POST | `/morning-calls/{occurrence_id}/received` | 앱의 첫 수신 확인을 기록한다. 반복 확인은 204다. |
| POST | `/morning-calls/{occurrence_id}/accept` | 통화를 연결하고 기존 `CallResponse`를 반환한다. |
| POST | `/morning-calls/{occurrence_id}/decline` | 회차를 거절한다. 같은 거절을 반복해도 204다. |

```json
{
  "hour": 7,
  "minute": 30,
  "timezone": "Asia/Seoul",
  "weekdays": [0, 1, 2, 3, 4],
  "enabled": true
}
```

요일은 월요일 0부터 일요일 6이다. IANA 시간대, 시간·분 범위, 요일 중복·공백을 검증한다.
응답에는 위 설정과 `id`, `character_id`, `revision`, UTC `next_fire_at`, `available_on_device`가 포함된다.
`available_on_device`는 이 예약이 요청한 기기로 울릴 수 있는지다. 예약은 계정에 하나지만 받을 수 있는지는
기기 플랫폼마다 다르다(안드로이드에서 건 성인 캐릭터 예약은 iPhone 으로 울리지 않는다). 꺼진 예약은 false 다.
iOS 는 false 인 예약에 기기 알람을 걸지 않는다.
비활성 예약은 `next_fire_at: null`이다. 최초 저장 시 현재 시각보다 뒤의 회차부터 예약한다.
등록할 때 기기 시간대를 전달하고, 여행 시 자동 변경하려면 클라이언트가 새 시간대로 PUT해야 한다.
서머타임으로 없는 현지 시각은 그날 건너뛰고, 두 번 나타나는 시각은 첫 번째만 사용한다.

활성 예약은 `active` 회원, 여자친구 단계 이상, 통화를 열 수 있는 캐릭터(일반 통화와 같은
`availability.call_allowed`)에 한해 허용한다. 콘텐츠 연령 접근 권한은 기존 정책을 재사용한다.
자격 판정은 `morning_call.service.require_eligible` 하나이고 목록·저장·발송·수락이 모두 부른다.
요청 길은 그 요청의 플랫폼·접속 국가로, 워커(회차 만들기·발송)는 **기기마다** 그 기기의 플랫폼
(`member_device.device_type`)과 계정의 성인 확인 국가(해외 자기 신고면 신고한 나라, 아니면 국내)로
판정한다(`app.services.viewer.device_viewer`). 받을 수 있는 기기에만 회차 푸시를 넣고, 하나도 없으면
회차는 `cancelled` 다. 발송 직전에 그 기기만 자격을 잃으면 그 작업만 `NOT_ELIGIBLE` 로 닫는다.
결제·월 구독료는 연결하지 않는다. 기기가 없어도 예약은 저장하며 해당 회차는
`no_devices`로 남긴다. 기기를 등록한 뒤 다음 회차부터 수신한다.

타인의 회차는 404다. 취소·만료·거절 회차의 수락은 `409 MORNING_CALL_NOT_AVAILABLE`이다.
이미 수락한 회차는 연결된 통화가 끝났어도 같은 `call_id`를 반환하며 새 통화를 만들지 않는다.
연결된 통화가 삭제된 경우 410이다. 수락 시 기존 활성 통화가 있으면 ADR-0024의 이어하기
규칙을 유지한다. 새로운 아침 전용 대화·오프닝·음성 생성은 별도 클라이언트·chat-svc 작업이다.

## Storage And Transactions

- `morning_call_schedule`: 현지 시각·요일·시간대, 버전, 활성 여부, 다음 UTC 실행 시각.
- `morning_call_occurrence`: 특정 회차, 만료 시각, 상태, 앱 수신 확인, 수락한 통화.
- `outbox_event`: `event_type='morning_call.push'`, 기기별 발송 작업, lease, 시도 횟수와 결과.

`(member_id, character_id)` 예약 유일성 및 `(schedule_id, scheduled_at)` 회차 유일성을
DB가 강제한다. 기기별 Outbox의 `deduplication_key`도 유일하다. 큐에는 기기 ID와 토큰의
해시만 저장하며 실제 FCM 토큰은 발송 준비 시 현재 기기 행에서 읽는다. 로그아웃·계정
전환·토큰 갱신이 있으면 이전 토큰으로 만든 작업을 폐기한다.

스케줄러는 `next_fire_at <= DB 시각`인 활성 예약을 `FOR UPDATE SKIP LOCKED`로 선점한다.
회차 생성·기기별 Outbox 생성·다음 반복 시각 갱신은 단일 트랜잭션이다. 기본 배치는 500이며
작업이 있으면 계속 처리하고 없으면 1초 대기한다. 오래 중단됐으면 놓친 회차 하나를
`expired`로 기록하고 현재 시각 이후로 이동한다. 과거 모든 회차를 재생하거나 개별 이력으로
복구하지 않는다. 여러 스케줄러가 같은 예약을 처리하지 못하도록 DB 잠금으로 직렬화한다.

발송은 Outbox만 선점해 커밋한 뒤 `schedule → occurrence → outbox` 순서로 다시 잠그고
버전·권한·기기를 확인한다. DB 트랜잭션을 끝낸 다음 외부 HTTP를 호출한다. lease 만료 후에는
다른 워커가 재선점할 수 있고, 결과 저장은 현재 lease 토큰과 기한이 맞을 때만 허용한다.
결제 워커는 다른 이벤트 종류만 소비하므로 모닝콜 작업을 가져가지 않는다.

## Delivery And Expiration

기본 회차 만료는 예정 시각부터 120초다. 기본 재시도 상한은 6회이고 지수 대기와 jitter를
사용한다. FCM의 `Retry-After`를 지키며 429는 최소 60초 대기한다. 재시도 예정 시각이 만료를
넘으면 만료 때 작업을 폐기하고 다시 발송하지 않는다. FCM HTTP 접수 결과는 Outbox에,
앱 수신은 `received_at`, 사용자 수락은 `accepted_at`에 각각 기록한다.

FCM에는 Android TTL, APNs expiration·collapse ID, Web Push TTL을 포함한다. 수신 payload는 다음 형태다.

```json
{
  "type": "morning_call",
  "occurrence_id": "123",
  "character_id": "7",
  "expires_at": "2026-09-28T22:32:00+00:00"
}
```

외부 발송과 DB 커밋 사이 장애 때문에 전달은 중복될 수 있다. 클라이언트는 `occurrence_id`로
중복을 억제하고 만료 시각을 검사해야 한다. 시간 변경·해지는 아직 발송하지 않은 작업을
무효화하지만 외부 HTTP 직전의 확인을 통과한 요청까지 회수하지는 못한다. 이미 표시된
알림을 눌러도 수락 API에서 취소·만료를 검사한다. 앱 수신 확인은 늦게 도착해도 기록하되
회차를 다시 활성화하지 않는다.

명확한 FCM `UNREGISTERED` 결과만 해당 기기 등록을 제거한다. 일반 400·403·404만으로
등록을 삭제하지 않는다. 사업자의 HTTP 200은 기기에서 울렸다는 보장이 아니다.
이 구현은 기존 FCM 일반 알림 전송이며 PushKit·CallKit·Android 전화 수신 UI는 포함하지 않는다.

### 기기 알람으로 울리는 iOS 기기

iOS 앱이 AlarmKit 알람을 건 예약은 그 기기에만 소리 없이(`interruption-level: passive`,
`sound` 없음, data `device_alarm: "1"`) 보낸다. 알림 센터에는 남아 알람의 '받기'가 찾아 쓴다.
앱은 알람을 맞출 때마다 다음을 보낸다. `alarms: null`은 기기 알람을 쓰지 않는다는 뜻이다.

```http
PUT /api/v1/me/morning-call-alarms
{"token": "<FCM token>", "alarms": [{"character_id": 7, "revision": 3}]}
→ 200 {"quiet_schedules": 1}   # 토큰이 이 회원의 기기가 아니면 404
```

일정이 바뀌면 그 회원의 표시가 있는 기기에 `morning_call.alarm_sync` 작업이 생기고 발송기가
background 푸시(`apns-push-type: background`, `apns-priority: 5`, `content-available: 1`,
data `type: "morning_call_sync"`)를 보낸다. 15분 안에 못 보내면 버린다. iOS가 앱을 깨울지는
보장되지 않는다(최선 노력). Android·웹 기기에는 이 표시가 없어 동작이 바뀌지 않는다.

## Deployment

배포 이미지에는 IANA 시간대 계산용 `tzdata`를 설치한다. 마이그레이션을 먼저 적용한다.

```sh
uv run alembic upgrade head
uv run python -m app.morning_call_worker --role all
```

API와 같은 이미지·DB 설정을 쓰되 API 프로세스 안에서 워커를 자동 시작하지 않는다.
프로세스를 분리하려면 각각 `--role scheduler`, `--role delivery`로 실행한다.
발송 역할은 `FCM_CREDENTIALS_FILE` 또는 `FCM_CREDENTIALS_JSON`이 없으면 시작에 실패한다.
두 자격증명 설정을 동시에 지정하지 않는다. JSON은 SecretStr로 다루고 파싱 오류에 키 내용을 남기지 않는다.

ECS API task는 `python -m app.service_processes`로 API와 발송 워커를 별도 자식 프로세스로
실행한다. 현재 배포 권한으로 관리되는 기존 ECS 서비스에 함께 배치하며 API task당 워커 풀은
2개 연결, overflow 0이다. API의 기존 DB 풀에 이 수량을 더해 fleet 연결 수를 계산한다.
어느 자식이든 종료하면 나머지도 종료하여 ECS가 task를 재시작한다. 종료 사다리는 API uvicorn의
graceful 상한 15초(`SERVER_GRACEFUL_SHUTDOWN_TIMEOUT_SECONDS`, 열린 SSE 중계를 닫고 클라이언트가
`Last-Event-ID`로 재개) < 감독자가 자식을 정리하는 20초 < task stop timeout 30초다. API와 워커는 함께 롤링
배포되고 독립 확장은 불가하다.
독립 확장이 필요하면 인프라에 전용 ECS 서비스를 추가하고 기존 워커 명령을 사용한다.

개인키의 정본은 deployments 저장소의 환경별 GitHub Secret `FCM_CREDENTIALS_JSON`이다.
배포 시 runner의 임시 env 파일에만 합성한 뒤 기존 SSM SecureString 동기화와 ECS secrets
주입을 사용한다. 키를 env Git 저장소·이미지·워크플로 로그에 넣지 않는다.

로컬 Compose에는 `morning-call` 프로필을 추가했다.

```sh
docker compose --profile morning-call up -d morning-call-worker
```

`.env`의 FCM 파일 경로는 컨테이너 내부 경로여야 한다. 키 파일은 별도 Compose override의
읽기 전용 volume 또는 secret으로 주입한다. 키를 이미지나 저장소에 복사하지 않는다.
API에도 101 이상의 스키마가 필요하다. 구버전 API로 롤백할 때 추가 테이블은 남겨 둔다.
101 downgrade는 예약 또는 모닝콜 Outbox 이력이 있으면 거부한다.

| Setting | 기본값 | 의미 |
|---|---|---|
| `MORNING_CALL_POLL_SECONDS` | 1 | 유휴 폴링 간격(초) |
| `MORNING_CALL_BATCH_SIZE` | 500 | 스케줄러 배치 크기 |
| `MORNING_CALL_DELIVERY_CONCURRENCY` | 8 | 발송 프로세스당 소비 루프 수 |
| `MORNING_CALL_EXPIRY_SECONDS` | 120 | 회차 유효 기간(초) |
| `MORNING_CALL_LEASE_SECONDS` | 60 | 작업 선점 기한(초) |
| `MORNING_CALL_MAX_ATTEMPTS` | 6 | 최대 시도 횟수 |

## Operations And Validation

`morning_call.heartbeat`는 정상 루프에서 30초마다 기록한다. 반복 실패 시 heartbeat가
갱신되지 않으므로 마지막 성공 heartbeat, 실행 지연, 만료 비율, `DEAD` 사유를 관찰한다.
DB pool 총량은 API·스케줄러·발송 프로세스 수를 합산해서 관리한다. 목표 시각의 집중 예약량과
사업자 한도는 아직 실측하지 않았으므로 기본 동시성 값은 처리량 보장이 아니다.

```sql
SELECT status, last_error, count(*)
FROM outbox_event WHERE event_type = 'morning_call.push'
GROUP BY status, last_error;

SELECT max(extract(epoch FROM (clock_timestamp() - next_fire_at))) AS schedule_lag_seconds
FROM morning_call_schedule WHERE enabled AND next_fire_at <= clock_timestamp();

SELECT percentile_cont(0.95) WITHIN GROUP
  (ORDER BY extract(epoch FROM (e.delivered_at - o.scheduled_at))) AS accepted_lag_p95
FROM outbox_event e JOIN morning_call_occurrence o ON o.id = e.aggregate_id
WHERE e.event_type = 'morning_call.push' AND e.status = 'SENT'
  AND o.scheduled_at >= clock_timestamp() - interval '1 day';
```

```sh
uv run pytest -q tests/services/test_morning_call.py tests/services/test_morning_call_transport.py tests/test_morning_call_api.py
uv run pytest -q tests/integration/test_morning_call_postgres.py tests/migrations/test_morning_call_migration.py
```

두 번째 명령은 폐기 가능한 PostgreSQL에 대한 `FINALIZATION_TEST_DATABASE_URL`(asyncpg)과
`MIGRATION_TEST_DATABASE_URL`(psycopg)이 필요하다. 기존 테스트 하니스가 별도 schema·DB를
만들고 정리한다. 앱 DB 설정을 테스트 대상으로 자동 사용하지 않는다.

iOS·웹·Android의 모닝콜 화면은 이 서버 예약 API를 사용한다. 저장·해지 실패 시 이전 상태를
유지하고 오류를 표시하며, 계정 전환 뒤 늦게 도착한 응답이 다른 계정의 예약을 덮지 않게 한다.
웹과 Android는 예약 관리만 제공하며 수신 기기는 같은 계정으로 로그인한 iPhone이라고 안내한다.

푸시 수신은 iOS에서 연결했다. FCM의 `MORNING_CALL` category는 열기·거절 동작을 제공한다.
앱은 회차 ID·캐릭터 ID·만료를 확인하고 수신 확인을 보낸다. 사용자가 받기를 누른 경우에만
수락 API를 호출하며, 그 응답의 통화 ID를 `VideoCallView`로 넘겨 중복 시작 호출을 피한다.
이미 끝난 통화는 다시 열지 않는다. 계정 로그인 시 푸시 토큰을 다시 등록하고 로그아웃 시
등록 해제를 요청한다. 네트워크 단절 중 로그아웃의 해제 성공은 보장할 수 없으므로 서버의
회차 소유권 확인은 항상 유지한다.

서버 예약 조회 성공 뒤 기존 `morningCall.*` 기기 반복 알림은 취소한다. 이전 기기 예약은
계정 정보가 없어 다른 회원에게 자동 이관하지 않으며, 사용자가 서버 예약을 새로 신청한다.
잠금화면 일반 알림과 앱 통화 진입을 지원한다. PushKit·CallKit의 전화 수신 UI, Android 푸시,
웹 푸시, 알람의 무음/집중 모드 강제 해제는 제공하지 않는다.

## Verified Integration

2026-09-30 검증 결과:

- 모닝콜·설정 자동 테스트 84개가 통과했다. 예약 → 스케줄러 → 큐 소비 → 수신 확인 →
  수락 → 재시도 시 같은 통화 ID 유지 흐름을 포함한다. 개인 `.env`의 외부 AI 키 영향을
  제거하기 위해 테스트 실행에서 `GEMINI_API_KEY`를 빈 값으로 덮었다.
- 일회용 PostgreSQL 16에서 동시 예약·작업 선점·중복 수락·마이그레이션 테스트 8개가 통과했다.
- 웹·Android·iOS 컴파일이 통과했다. 웹 저장 상태 테스트에서 저장/해지 실패 보존,
  계정 변경 후 늦은 저장 응답·조회 응답 무시를 확인했다.
- iOS Simulator에서 알림 만료·잘못된 payload·처리 완료 회차 중복 억제 XCTest 3개가 통과했다.
- FCM HTTP는 테스트 대역이다. 실제 푸시 수신, 잠금화면 표시 및 실기기 통화는 아직 검증하지 않았다.

## Device Test And Release

1. API 이미지에 migration `101_morning_call`을 적용하고 API를 갱신한다.
2. 동일 Firebase 프로젝트의 서비스 계정 파일을 워커에 읽기 전용으로 제공하고 Firebase의 APNs 설정을 확인한다.
3. API와 같은 DB 설정·이미지로 전용 워커를 실행한다. 컨테이너 환경 예시는
   `deploy/morning-call-worker.compose.yaml`이다. API 이미지·환경 파일·키 파일 경로가 없으면
   Compose가 시작을 거절한다. 키는 Git에 추가하지 않는다.
4. 새 iOS 빌드에서 여자친구 단계 회원으로 로그인하고 알림을 허용한다. 웹/앱에서 현재보다
   2분 뒤 시각으로 예약한다. 서버의 `next_fire_at`과 기기 시간대를 대조한다.
5. 앱을 배경으로 보내 알림 수신 후 열기 → 받기로 통화가 열리는지 확인한다. 같은 회차를
   다시 눌러 중복 통화가 생기지 않는지도 확인한다. 거절·만료·예약 해지도 각각 확인한다.
6. 테스트 예약을 해지한다. 사업자 접수(SENT), 기기 수신(received_at), 수락(accepted_at)을
   서로 구분해 기록한다. 발송 자격증명과 실기기 확인 없이 운영 완료로 표기하지 않는다.

## References

- [Firebase error codes](https://firebase.google.com/docs/cloud-messaging/error-codes): 사업자 오류와 재시도 정책의 근거다.
- [Firebase message lifespan](https://firebase.google.com/docs/cloud-messaging/customize-messages/setting-message-lifespan): 알림 만료 설정의 근거다.
- [Morning Call Domain](../llmwiki/domains/morning-call.md): 예약·회차·통화 연결의 유지 규칙이다.
