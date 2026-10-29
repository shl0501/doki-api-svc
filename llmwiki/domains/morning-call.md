---
schema_version: "llmwiki-1.0"
id: "DOMAIN-MORNING-CALL-001"
type: "domain"
title: "Morning Call Domain"
description: "Timezone-aware recurring morning calls with transactional PostgreSQL outbox, expiring device delivery, and idempotent call acceptance"
status: "draft"
owners:
  - "TBD"
tags:
  - "morning-call"
  - "scheduling"
  - "outbox"
applies_to:
  - "app/services/morning_call"
  - "app/api/routes/morning_call.py"
  - "app/models/morning_call.py"
  - "app/morning_call_worker.py"
  - "alembic/versions/101_morning_call.py"
  - "app/services/morning_call/device_alarms.py"
  - "app/services/morning_call/missed.py"
  - "alembic/versions/136_device_morning_call_alarms.py"
  - "app/services/viewer.py"
source_refs:
  - kind: "raw"
    path: "llmwiki/raw/2026-09-27-morning-call.md"
  - kind: "raw"
    path: "llmwiki/raw/2026-10-29-morning-call-device-platform.md"
related_docs:
  - "auth-domain.md"
  - "content-access.md"
  - "../decisions/ADR-0024-resumable-call.md"
verification: "corroborated"
created_at: "2026-09-27"
updated_at: "2026-10-29"
---
# Morning Call Domain

## Ownership

`morning_call_schedule`은 사용자 현지 시간·IANA 시간대·요일·버전·다음 UTC 실행의 원본이다.
`morning_call_occurrence`는 특정 회차와 수락한 통화를 보존한다. `outbox_event`의
`morning_call.push`는 기기별 전달·재시도만 소유한다. 클라이언트 로컬 예약은 서버 원본이 아니다.

## Invariants

- 회차 생성·Outbox 삽입·다음 실행 갱신을 하나의 트랜잭션으로 커밋한다.
- 회원·캐릭터당 반복 예약은 하나이고, 예약·예정 시각당 회차도 하나다. 재시도로 같은 회차를 다시 만들지 않는다.
- 시간 변경·해지는 버전을 올리고 미수락 회차를 취소한다. 외부 발송 직전에도 버전과 권한을 확인한다.
- 선점은 `SKIP LOCKED`와 유한 lease로 처리하며 외부 HTTP 중에는 DB 잠금을 유지하지 않는다.
- 결과 반영은 현재 lease 토큰과 만료 시각을 검사한다. 중복 외부 전달은 가능하므로 클라이언트도 회차 ID로 중복을 억제한다.
- 기기 ID·토큰 해시·현재 소유자가 일치해야 발송한다. 토큰 원문은 큐와 로그에 남기지 않는다.
- DB 시각으로 예약·만료·선점을 판단하고 외부 전송의 TTL도 회차 만료에 맞춘다.
- 발송 직전에 회원의 계정 언어와 캐릭터의 언어별 이름을 읽어 회차·부재중 알림 문구를 만든다.
- 수락한 통화 ID는 다시 수락해도 바뀌지 않는다. 기존 통화의 이어하기 계약과 콘텐츠 접근 정책을 우회하지 않는다.
- 자격(활성 회원·여자친구 단계·콘텐츠 접근·통화 허용)은 한 함수가 정하고 목록·저장·발송·수락이 같이 쓴다.
  예약은 계정에 하나지만 받을 수 있는지는 기기 플랫폼마다 다르다. 요청 밖(워커)은 요청 문맥이 없으므로 기기마다
  기기 플랫폼과 계정의 성인 확인 국가로 판정한다. 목록은 요청한 기기로 울릴 수 있는지(`available_on_device`)를 싣는다.

## Initial Product Policy

활성 회원의 여자친구 단계 캐릭터를 대상으로 무료 예약을 제공한다. 과금은 연결하지 않는다.
기본 유효 기간은 30초이며(2026-10-12, 120초에서 줄임) 기간이 지난 회차는 장애 복구 후 발송하지 않는다. 누락된 모든
과거 회차를 만들지 않고 다음 미래 예약으로 이동한다. 서머타임 gap은 건너뛰고 fold는 첫
시각만 사용한다. 앱이 시간대를 갱신하기 전까지 저장된 시간대를 유지한다.

FCM 접수와 실제 기기 수신, 수락은 별도다. 수신 확인은 클라이언트가 보내야 하며 FCM 접수
성공으로 추정하지 않는다. 잠금화면 전화 UI, 아침 전용 오프닝·음성, 결제는 이 구현 밖이다.

## Runtime And Validation

API 프로세스와 별도로 `python -m app.morning_call_worker`를 실행한다. 초기에는 두 루프를
같은 프로세스에 두고 필요 시 `--role`로 스케줄러와 발송을 분리한다. SQS·Redis 큐는 추가하지 않는다.
ECS에서는 `app.service_processes`가 기존 API task 안에서 두 프로세스를 감독한다. 자식 하나라도
종료하면 task 전체를 종료하며 워커 전용 DB 풀은 task당 최대 2개다. 독립 확장에는 별도
서비스가 필요하다. 발송 자격증명은 파일 또는 SecureString으로 주입한 JSON 중 하나를 쓴다.
스케줄러와 발송의 짧은 DB 작업은 `db_work_session("background", ...)`을 통과한다.
외부 푸시 HTTP 전에는 세션과 DB 작업 permit을 반환하고 취소 시에도 세션 정리를 끝낸다.
PostgreSQL 동시성 테스트는 중복 회차·중복 수락·최초 예약 경합·작업 선점을 검증한다.
배포·API·실기기 후속 범위는 [운영 문서](../../docs/morning-call.md)에 있다.

## Client Integration

iOS·웹·Android는 서버 예약을 원본으로 사용한다. 웹·Android는 예약 관리, iOS는 FCM 수신과
회차 수락·거절 및 기존 통화 화면 진입까지 제공한다. iOS의 기존 기기 전용 예약은 서버 조회
성공 뒤 취소하며, 계정 정보 없는 예약을 임의로 이전하지 않는다. 로그인·로그아웃은 푸시 기기
등록·해제를 수행하고 회차 접근 권한은 서버에서 매번 확인한다.

### Device Alarm Mirroring (iOS AlarmKit)

iOS 앱은 서버 예약을 AlarmKit 기기 알람으로 똑같이 걸고, 알람이 걸린 예약을
`PUT /api/v1/me/morning-call-alarms`로 알린다. 서버는 `member_device.morning_call_alarms`에
`{schedule_id: revision}`을 기기 단위로 저장한다. 발송 시 그 기기·예약·버전이 일치할 때만 APNs
`sound`를 빼고 `interruption-level: passive`로 보낸다. 표시가 없는 기기(Android, 알람 권한을 거부한
iOS, 구버전 앱)와 버전이 어긋난 기기는 이전처럼 소리 푸시를 받는다. 판단이 어긋나면 항상 소리를
내는 쪽으로 기운다. 토큰 주인이 바뀌면 표시를 비운다.

일정을 저장·해지하면 같은 트랜잭션에서 표시가 있는 기기마다 `morning_call.alarm_sync` Outbox를
만든다. 발송기는 content-available background 푸시를 보내 앱이 알람을 다시 맞추게 한다. iOS가
앱을 깨우는 것은 보장되지 않으므로 최선 노력이며, 앱은 다시 앞으로 올 때도 목록을 맞춘다.
더 새 버전이 생긴 동기화 작업은 `SUPERSEDED`로 버린다.

### Missed Call Notice

회차가 유효 기간 안에 수락·거절되지 않아 `expired`가 되면, 스케줄러가 같은 트랜잭션에서
그 회차 푸시가 접수(`SENT`)된 기기마다 `morning_call.missed` Outbox를 만든다. 울린 적 없는
기기에는 부재중을 보내지 않는다. 발송기는 소리 없는 알림을 보낸다. Android는 data message
(`type: morning_call_missed`, 제목·본문 포함)로 받아 앱이 울리던 알림을 걷고 부재중 알림을 띄운다.
iOS는 같은 `apns-collapse-id`로 울리던 회차 알림을 바꾸고 `content-available`로 앱을 깨워 기기 알람을
멈추게 한다(최선 노력). 부재중 작업은 12시간 안에 못 보내면 버리고, 결과 처리는 동기화 푸시와 같다.

자동 테스트는 사업자 요청을 대체하므로 실제 기기에서 울렸다는 증거가 아니다. 실제 수신은
FCM/APNs 설정, 워커 운영, 새 iOS 빌드 설치 후 별도 검증한다.
