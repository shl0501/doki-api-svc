# 이어하기를 제외한 UID·스테이지 통합 브랜치 재구성 설계

## 결정 요약

현재 `codex/uid-api-rollout` 브랜치에서 이어하기 변경을 역방향으로 수정하지 않는다.
대신 UID 전환과 스테이지 해금이 모두 통합되었고 이어하기는 아직 들어오지 않은
`9e5371e`를 기준점으로 새 브랜치 `codex/uid-stage-rollout-clean`을 만든다. 여기에
현재 `origin/main`을 머지하고 마이그레이션 체인만 선형화한다.

기존 `codex/uid-api-rollout` 브랜치와 작업 트리는 비교 및 복구 자료로 보존한다.
새 브랜치가 코드 테스트, 깨끗한 Docker 데이터베이스, iOS 시뮬레이터 검증을 모두
통과하기 전에는 기존 브랜치를 초기화하거나 삭제하지 않는다.

## 배경과 확인된 커밋 계보

현재 통합 브랜치의 핵심 계보는 다음과 같다.

```text
9e5371e  UID 전환 + 스테이지 해금 통합
    |
568e7ca  이어하기 백엔드 머지
    |
e80c0a7  origin/main 머지
    |
87a7691  마이그레이션 선형화
```

`9e5371e`의 첫 번째 부모에는 UID 전환 커밋 묶음이 있고, 두 번째 부모에는
스테이지 해금 검증 커밋 묶음이 있다. `568e7ca`부터 이어하기 API, 통화별 run
바인딩, 통화별 스트리밍 턴 바인딩, 재진입 스냅숏, 관련 마이그레이션과 테스트가
추가되었다.

`git merge-tree --write-tree 9e5371e origin/main`으로 사전 확인한 결과,
`9e5371e`에 현재 `origin/main`을 머지하는 과정에는 파일 충돌이 없다. 따라서
이어하기를 제거하기 위해 32개 파일의 변경을 선별하여 되돌리는 것보다, 이어하기
직전의 통합 지점에서 새 브랜치를 구성하는 편이 변경 근거가 명확하고 검증도 쉽다.

## 목표

1. UID 기반 캐릭터 위임과 readiness 정책을 유지한다.
2. 성공한 통화의 서버 권위 스테이지 해금을 유지한다.
3. 현재 `origin/main`의 단계별 소개와 첫 대사 음성 변경을 포함한다.
4. 통화 이어하기의 공개 API, 내부 상태, DB 스키마, 문서와 테스트를 최종 트리에서
   완전히 제외한다.
5. 통화 재진입은 기존 제품 동작처럼 새로운 도전으로 시작한다.
6. 깨끗한 PostgreSQL에서 마이그레이션이 하나의 head로 적용되도록 한다.
7. Docker 통합 환경과 iOS 시뮬레이터에서 실제 사용자 흐름을 검증한다.

## 비목표

1. `relationship-quest-chat` 서비스가 자체적으로 제공하는 chapter 재개 기능은
   변경하지 않는다. 이것은 백엔드 앱의 영상통화 재진입 기능과 다른 경계에 있다.
2. `streaming-gateway`의 RTC 연결 복구 기능은 변경하지 않는다.
3. 통화 종료, UID 전환 또는 스테이지 해금의 제품 정책을 새로 설계하지 않는다.
4. 현재 로컬 Docker 볼륨을 파괴적으로 마이그레이션하거나 삭제하지 않는다.
5. 검증이 끝나기 전에 `main`을 변경하거나 원격 브랜치를 강제로 갱신하지 않는다.

## 선택한 재구성 방식

### 1. 기존 통합 브랜치를 보존한다

현재 브랜치 `codex/uid-api-rollout`과 작업 트리
`/Users/johnhuh619/projects/backend-deprecated/.worktrees/uid-api-rollout`을 그대로
보존한다. 이 브랜치는 최종 머지 후보가 아니라, 이어하기가 포함된 비교 기준과
복구 지점으로 사용한다.

현재 브랜치에 작성된 이 설계 문서와 후속 실행 계획은 별도 문서 커밋으로 만든다.
새 통합 브랜치를 만든 뒤에는 해당 문서 커밋만 새 브랜치에 옮긴다. 이어하기 코드
커밋은 옮기지 않는다.

### 2. 이어하기 직전 커밋에서 새 브랜치를 만든다

새 브랜치 이름은 `codex/uid-stage-rollout-clean`으로 정한다. 새 작업 트리는
`/Users/johnhuh619/projects/backend-deprecated/.worktrees/uid-stage-rollout-clean`에
만든다. 브랜치 기준점은 `9e5371e`로 고정한다.

이 기준점에는 다음 변경이 이미 포함되어 있다.

- UID 기반 캐릭터 카탈로그 동기화와 chat-svc 위임이 포함되어 있다.
- canonical UID 검증과 settlement 계약 보강이 포함되어 있다.
- 스테이지 해금 API 계약과 요청 세션 간 해금 검증이 포함되어 있다.
- 한마디 이상 대화한 통화에 다시 들어오면 새 도전을 만드는 기존 동작이 포함되어
  있다.

### 3. 현재 main만 다시 머지한다

새 브랜치에 현재 `origin/main`을 일반 merge commit으로 통합한다. 이 머지는 다음
변경을 가져온다.

- 콘텐츠 신고와 캐릭터 차단 기능을 포함한다.
- 회원 프로필과 게스트 제한을 포함한다.
- 통화 재진입을 대화 여부로 판정하는 main의 기존 수정 사항을 포함한다.
- 단계별 소개, 단계별 첫 대사, 첫 대사 음성 선생성을 포함한다.
- voice set 복구 마이그레이션을 포함한다.

이어하기 브랜치 `codex/resumable-video-call-backend`와 merge commit `568e7ca`는
새 계보에 포함하지 않는다.

## 마이그레이션 설계

최종 마이그레이션 체인은 다음과 같이 선형화한다.

```text
038_character_catalog
  -> 039_voice_set
  -> 040_character_uid_runtime
  -> 041_moderation
  -> 042_member_profile
  -> 044_voice_set_repair
  -> 045_stage_intro
  -> 046_opening_audio
```

구체적으로 `041_moderation.down_revision`을 `040_character_uid_runtime`으로
설정하고, `046_opening_audio.down_revision`을 `045_stage_intro`로 설정한다.
`044_voice_set_repair.down_revision`은 `042_member_profile`을 유지한다.

`043_resumable_video_call` 파일과 revision은 새 브랜치에 존재하지 않는다. 숫자가
연속적이지 않아도 Alembic revision ID와 부모 연결이 올바르면 문제가 없으므로,
빈 번호를 채우기 위한 가짜 마이그레이션을 만들지 않는다.

현재 로컬 DB에 `043_resumable_video_call`이 적용되어 있더라도 이 설계에서는 해당
볼륨을 downgrade하지 않는다. 스키마 검증은 별도의 깨끗한 PostgreSQL 볼륨에서
처음부터 `head`까지 적용한다. 만약 `043_resumable_video_call`이 공유 개발,
스테이징 또는 운영 DB에 적용된 사실이 발견되면 작업을 중단하고, 기존 revision을
삭제하는 대신 forward 보정 마이그레이션을 설계한다.

## 최종 통화 수명주기

최종 브랜치의 통화 시작 동작은 `9e5371e`와 현재 main의 기존 정책을 따른다.

1. 통화 시작 요청은 회원과 캐릭터 쌍을 잠가 중복 생성을 막는다.
2. 활성 통화가 있지만 사용자가 아직 한마디도 보내지 않았다면, 네트워크 재시도나
   화면 초기화 중복 요청으로 보고 기존 통화를 반환한다.
3. 활성 통화에서 사용자가 한마디 이상 보낸 뒤 다시 시작 요청이 오면, 기존 통화를
   종료 상태로 바꾸고 새 `VideoChatting` 행을 만든다.
4. 새 통화는 현재 관계 단계의 다음 단계에 도전하며, chat-svc의 기존 run을
   `reset_for_new_call`로 닫고 새 대화 문맥을 시작한다.
5. 이전 통화의 대화 내용, 사용한 턴 수, 남은 턴 수와 미완료 스트리밍 턴은 새 통화에
   복원하지 않는다.
6. 명시적인 통화 종료가 성공적으로 정산되었을 때만 관계 단계를 올린다.

## 공개 API 경계

통화 시작 응답은 기존 `CallResponse`를 사용하며, 클라이언트가 사용하는 핵심 필드는
`call_id`와 `mission_stage`이다. 다음 이어하기 전용 계약은 최종 트리에 없어야 한다.

- `CallStartResponse`가 없어야 한다.
- `resumed` 필드가 없어야 한다.
- run의 턴 수와 메시지를 담는 `session` 필드가 없어야 한다.
- 대화 목록의 `active_call` 필드가 없어야 한다.
- 스트리밍 요청의 `callId` 또는 `call_id` 필드가 없어야 한다.
- 공개 요청이나 응답에 chat-svc `run_id`가 노출되지 않아야 한다.

통화 종료 응답의 `stage`, `result_video_url`, `final_dialogue`, `reason_codes`는
스테이지 해금과 결과 화면에 필요하므로 유지한다.

## 내부 데이터 경계

이어하기를 위해 추가된 다음 내부 항목은 최종 트리에 없어야 한다.

- `video_chatting.chat_svc_run_id` 컬럼과 인덱스가 없어야 한다.
- `video_chatting.settlement_stage`, `result_video_url`, `final_dialogue`,
  `reason_codes` 스냅숏 컬럼이 없어야 한다.
- `chat_stream_turn.video_chatting_id` 컬럼과 인덱스가 없어야 한다.
- `app/services/conversation/call_runtime.py`가 없어야 한다.
- 활성 통화에 run을 영구 바인딩하는 스트리밍 admission과 recovery 로직이 없어야
  한다.
- 통화별 미완료 스트리밍 턴을 찾아 재연결하는 ledger 메서드가 없어야 한다.

`chatting_history.video_chatting_id`는 기존 통화 시작·종료 마커와 메시지를 통화
이력에 연결하는 필드이므로 유지한다. `chat_stream_turn.chat_svc_run_id`도 일반적인
스트리밍 멱등성과 복구에 사용되므로 유지한다.

## 클라이언트 범위

iOS의 `CallSessionAPI.Session`과 웹의 `CallStartResponse`는 이미 `call_id`와
`mission_stage`만 읽는다. 이어하기 스냅숏을 소비하는 코드가 없으므로, 재구성 과정에서
iOS와 웹 소스 코드를 수정하지 않는다.

라이브 검증에서는 클라이언트 변경이 없다는 사실도 함께 확인한다. 서버가 기존 응답
계약을 반환하고, iOS가 새 `call_id`를 사용해 통화를 정상적으로 시작하면 성공으로
판정한다.

## 실행 단계

### 단계 1. 현재 상태를 고정한다

1. 관련 저장소의 브랜치, HEAD, 작업 트리 상태를 기록한다.
2. `codex/uid-api-rollout`에 추적되지 않은 파일이나 미커밋 변경이 없는지 확인한다.
3. 설계 문서와 실행 계획 문서 커밋을 식별한다.
4. 어떤 브랜치나 작업 트리도 삭제하지 않는다.

### 단계 2. 격리된 새 브랜치를 구성한다

1. `9e5371e`에서 `codex/uid-stage-rollout-clean` 브랜치를 만든다.
2. 별도의 worktree를 사용해 기존 통합 작업 트리와 파일 상태를 분리한다.
3. `origin/main`을 fetch한 뒤 대상 SHA를 고정하고 일반 merge commit으로 통합한다.
4. 예상하지 않은 충돌이 발생하면 자동 해결하지 않고, 사전 `merge-tree` 결과와 실제
   원격 HEAD가 달라졌는지 확인한다.

### 단계 3. 마이그레이션 체인을 정리한다

1. `040_character_uid_runtime`이 존재하는지 확인한다.
2. `041_moderation`의 부모를 `040_character_uid_runtime`으로 연결한다.
3. `044_voice_set_repair`의 부모가 `042_member_profile`인지 확인한다.
4. `046_opening_audio`의 부모를 `045_stage_intro`로 연결한다.
5. Alembic heads가 하나인지 확인한다.
6. 깨끗한 PostgreSQL에서 빈 DB부터 `head`까지 upgrade한다.

### 단계 4. 이어하기 잔존물을 검사한다

1. 새 브랜치 계보에 `568e7ca`와 `9e0b8d9`가 포함되지 않았는지 확인한다.
2. 이어하기 전용 파일과 마이그레이션이 존재하지 않는지 확인한다.
3. 공개 API 스키마와 문서에 `resumed`, `active_call`, call session snapshot 또는
   스트리밍 `callId`가 남지 않았는지 확인한다.
4. 모델과 생성된 schema 문서에 이어하기 전용 컬럼과 인덱스가 남지 않았는지 확인한다.
5. `relationship-quest-chat`과 `streaming-gateway`의 독립적인 resume 코드는 검사
   결과에서 제외하고 수정하지 않는다.

### 단계 5. 코드 테스트를 계층별로 실행한다

1. 마이그레이션 체인 및 UID migration 테스트를 실행한다.
2. UID 카탈로그 동기화, readiness와 settlement 계약 테스트를 실행한다.
3. 통화 재진입과 새 도전 생성 테스트를 실행한다.
4. 스테이지 성공 종료와 요청 세션 간 해금 테스트를 실행한다.
5. 스트리밍, 통화 종료, 게스트 제한 회귀 테스트를 실행한다.
6. 백엔드 전체 테스트 스위트를 실행한다.

각 계층에서 실패하면 다음 계층으로 넘어가지 않는다. 실패가 원래 main에서도 발생하는지
비교해야 할 때에는 동일한 환경에서 `origin/main` 기준 테스트 결과를 별도로 기록한다.

### 단계 6. Docker 통합 환경을 검증한다

1. 기존 사용자의 로컬 볼륨과 다른 프로젝트 이름 또는 볼륨 이름을 사용한다.
2. backend, relationship-quest-chat, voice-service, streaming-gateway와 필요한
   인프라 서비스를 새 브랜치 조합으로 기동한다.
3. health check와 마이그레이션 적용 상태를 확인한다.
4. UID 동기화와 캐릭터 readiness가 정상인지 API로 확인한다.
5. 통화 시작, 메시지 스트리밍, 통화 종료와 스테이지 해금을 API 수준에서 검증한다.

### 단계 7. iOS 시뮬레이터 라이브 테스트를 실행한다

1. iOS 앱이 로컬 Docker API와 gateway를 바라보도록 실행한다.
2. 테스트 회원과 준비된 캐릭터로 통화를 시작한다.
3. 첫 통화의 `call_id`를 기록하고 한 턴 이상 대화한다.
4. 종료 API를 호출하지 않은 상태로 통화 화면에서 나간다.
5. 같은 캐릭터의 통화 화면에 다시 진입한다.
6. 두 번째 `call_id`가 첫 번째와 다르고, 대화 표시와 턴 수가 초기 상태인지 확인한다.
7. 이전 대화를 참조하는 응답이 나오지 않는지 확인한다.
8. 통화를 성공으로 종료하고 서버 응답의 `stage`와 앱의 잠금 해제 상태가 일치하는지
   확인한다.
9. 앱을 재실행한 뒤에도 서버 단계가 유지되는지 확인한다.

### 단계 8. 최종 통합 후보를 확정한다

1. 새 브랜치와 `origin/main`의 최종 diff를 검토한다.
2. diff가 UID 전환, 스테이지 검증, 마이그레이션 선형화와 계획 문서로 한정되는지
   확인한다.
3. 기존 `codex/uid-api-rollout`과 비교하여 의도적으로 빠진 변경이 이어하기 묶음과
   해당 묶음에만 의존하는 테스트·문서인지 확인한다.
4. 모든 검증 결과를 정리한 뒤 사용자에게 로컬 머지, PR 생성 또는 브랜치 보존 중
   하나를 선택받는다.

## 실패 처리와 복구 정책

- 새 브랜치 구성에 실패해도 기존 `codex/uid-api-rollout`은 수정하지 않는다.
- merge 중 예상하지 않은 충돌이 발생하면 merge를 중단하고 원격 main 변경을 다시
  분석한다.
- Alembic head가 둘 이상이면 임의로 stamp하지 않고 revision 부모 관계를 수정한다.
- 깨끗한 DB upgrade가 실패하면 Docker 라이브 테스트로 넘어가지 않는다.
- API 테스트가 통과해도 시뮬레이터에서 같은 `call_id`가 재사용되면 실패로 판정한다.
- 음성 또는 RTC 문제가 발생하면 통화 수명주기 문제와 분리하여 기록한다. UID와
  스테이지 검증을 음성 문제 때문에 성공으로 추정하지 않는다.
- 기존 브랜치와 worktree의 삭제는 새 브랜치가 main에 통합된 뒤 별도의 명시적 승인
  하에서만 수행한다.

## 성공 기준

다음 조건을 모두 충족해야 재구성이 완료된 것으로 본다.

1. 새 브랜치가 `9e5371e`와 현재 `origin/main`을 포함한다.
2. 새 브랜치가 `568e7ca`, 이어하기 기능 브랜치와 그 후속 커밋을 포함하지 않는다.
3. Alembic이 하나의 head를 가지며 깨끗한 PostgreSQL에서 전체 upgrade가 성공한다.
4. 이어하기 공개 API, 전용 모델 컬럼, 런타임 파일, 테스트와 문서가 최종 트리에 없다.
5. UID 전환 관련 테스트가 통과한다.
6. 스테이지 해금 관련 테스트가 통과한다.
7. 백엔드 전체 테스트가 통과한다.
8. Docker API 테스트에서 재진입 시 새로운 `call_id`가 발급된다.
9. iOS 시뮬레이터에서 이전 대화와 턴 수가 복원되지 않는다.
10. 성공 종료 후 스테이지가 서버와 앱에서 모두 해금되고 앱 재실행 후에도 유지된다.

## 최종 머지 원칙

새 브랜치가 모든 성공 기준을 충족하기 전에는 main에 머지하지 않는다. 검증이 끝나면
`origin/main` 기준 최종 diff와 테스트 증거를 다시 확인하고, 사용자가 선택한 방식으로만
통합한다. 기존 이어하기 포함 브랜치는 검증과 통합이 끝날 때까지 보존한다.
