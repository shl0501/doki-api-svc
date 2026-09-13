# Stage Consolidation (062)

## Contract

캐릭터의 플레이 단계는 `character_stage` 한 행으로 정의한다. 기존 chapter와 stage는 같은 비즈니스 엔티티이고 자유 통화는 특전이다. `display_name`은 선택 화면의 표시 이름, `title`은 대화 콘텐츠 제목으로 각각 보존한다. 내부 모드는 `MISSION` / `FREE_CHAT`이며 기존 외부 API의 `CHAPTER`, `chapterUid`, URL은 경계에서 변환한다.

기존 stage ID와 chapter UUID는 보존한다. `(character_id, stage_no)`는 UNIQUE이고 클립·단계 미디어·소개 페이지는 FK를 참조한다. 회원의 `cleared_stage_count`는 콘텐츠 정의와 다른 진행 상태다. 대화 생성·판정 콘텐츠의 소유권은 chat-svc에 남고, 동기화는 표시 이름·소개·운영 메모를 덮어쓰지 않는다.

## Migration

`062_stage_consolidation`은 061_chat_history_refs 이후 점검 중 일괄 전환한다. 과거 마이그레이션은 수정하지 않는다. 025가 만든 nullable stage_id는 ORM에서 사용되지 않아 오래된 값일 수 있다. 현재 런타임의 `(character_id, stage)`를 기준으로 재연결한다. seed에서는 클립 203행의 FK가 NULL이고 74행이 번호와 달랐으며, 미디어의 FK는 모두 NULL이었다.

stage 17행과 chapter 26행을 통합한 새 seed는 stage 26행이다. 클립 1,059행·미디어 1,374행·파일 1,682행·배치 73행·소개 60행과 파일 key는 보존한다. chapter에만 있던 9행은 표시 정보를 NULL로 두고 추가한다. 실제 DB는 이 숫자와 다를 수 있으므로 매핑 정합성으로 검증한다.

정산·종료 UUID와 저장 settlement JSON의 키를 stage로 이관한다. 기존 통화는 run UUID로 정확히 확인할 수 있을 때만 stage FK를 채운다. 미션 숫자를 자유 통화 식별자로 추측하지 않으며, 식별 불가 과거 통화의 FK는 NULL로 보존한다. 새 통화는 run 연결 시 stage가 확정된다.

## Maintenance Runbook

1. api-svc와 backoffice의 대응 버전 및 새 seed를 함께 준비한다. 서비스·작업별 현재 이미지 태그를 기록한다.
2. 신규 요청과 관리 쓰기를 차단하고 진행 중 스트리밍·종료 작업을 정리한다. 관련 API·worker·backoffice를 중지해 쓰기 주체가 없음을 확인한다.
3. 대상 DB의 전체 백업을 확보하고 격리 DB에서 복원 가능함을 확인한다. 암호나 연결 문자열은 문서·로그에 기록하지 않는다.
4. 대상 연결을 `STAGE_PREFLIGHT_DATABASE_URL` 환경변수로 전달해 다음 읽기 전용 점검을 실행한다. 실패 시 나열된 중복·매핑 누락·모드 충돌을 해결하기 전 이관하지 않는다.

```sh
uv run python -m scripts.stage_preflight
uv run alembic upgrade head
```

5. 두 서비스의 새 버전을 기동한다. 기존 데이터가 있는 DB에 seed를 강제 교체하지 않는다. 새 DB만 새 seed를 적재한다.
6. 프로필 표시·소개·클립 재생, 미션 PASS/FAIL·재도전·자유 통화, 종료 작업 복구, backoffice 카탈로그 동기화를 점검한다. FK 오류·UID 불일치·정산 재시도 실패가 없음을 확인한 뒤 요청을 재개한다.
7. 롤백은 관련 쓰기를 중지한 상태에서 점검 백업과 이전 애플리케이션을 함께 복원한다. 자동 downgrade는 제공하지 않는다. 요청 재개 후 생긴 데이터는 백업 복원만으로 보존되지 않으므로 장애 조치 전에 별도로 보존·대조한다.

## Verification

- PostgreSQL: 이전 스키마 데이터 이관, stale FK 복원, UUID·표시 이름·제목 보존, 사전 점검 실패의 원자성, 신규 DB seed 재적재.
- 서비스: stage 기반 등록·조회·폴백·카탈로그 동기화, 기존 외부 응답 유지, run 연결 및 정산 멱등성.
- 스키마: 이관 DB와 api-svc·backoffice ORM의 컬럼·타입·NULL·UNIQUE·FK·인덱스 정합성.

```sh
uv run pytest
python scripts/llmwiki validate
python scripts/sync-agent-skills --check
```

PostgreSQL 테스트에는 격리 DB 관리용 `MIGRATION_TEST_DATABASE_URL` 및 `FINALIZATION_TEST_DATABASE_URL`이 필요하다. 운영 DB를 테스트 대상으로 쓰지 않는다.

## Implementation Validation (2026-09-08)

- API 전체 실행: 668 passed, 1 failed. 실패는 메모리 SQLite 공유 연결에서 워커와 조회의 트랜잭션이 간섭한 테스트였다. 워커 테스트를 독립 연결의 파일 SQLite로 변경한 뒤 해당 모듈 16개가 모두 통과했다.
- 최종 seed 거부·stage 서비스·프로필 검사 26개 통과. 위 수정 후 전체 테스트 재실행은 하지 않았다.
- Backoffice 전체 139 passed. PostgreSQL 이관·정산 통합 검사는 API 전체 실행에 포함되어 통과했다.
- LLMWiki validation 및 skill 동기화 검사 통과. 통합 대상 외 seed 테이블은 이전 스냅샷과 정확히 일치한다.
- 실제 서비스 DB는 변경하지 않았다. DB 이관은 격리 PostgreSQL에서만 검증했다.

## Subsequent API Rename

이번에는 외부 계약을 유지했다. 후속 작업은 `/characters/{id}/chapters`, backoffice `/chapters/sync`, `chapterUid`, `chapterSlug`, `chapterSlots`, `entryStage`, chat-svc의 chapter 카탈로그·run·settlement 계약을 함께 전환한다. UUID 값은 그때도 유지한다. 숫자 stage를 받는 기존 콘텐츠 API는 경계에서 stage ID로 해석한다.

## Main Integration Validation (2026-09-08)

최신 main의 대화 이력 참조 변경을 보존하고 stage 이관을 `061_chat_history_refs` 다음 `062_stage_consolidation`으로 연결했다. 마이그레이션 44개와 PostgreSQL 종료·정산 5개가 통과했다. API 전체 실행은 653 passed, 2 failed, 5 skipped였고, 실패한 복구 테스트의 구 모델 참조 및 동시성 테스트의 누락된 원격 조회 모킹을 수정했다. 수정 후 해당 모듈은 각각 4개와 2개 모두 통과했다. 마지막 테스트 수정 후 전체 실행은 반복하지 않았다.

앞서 생성한 로컬 DB는 개발 중 `061_stage_consolidation` 리비전이다. 최종 main으로 재기동할 때는 deployments 로컬 reset 후 up으로 새 체인을 적용한다. 이 개발용 리비전을 운영 DB에 stamp하지 않는다.
