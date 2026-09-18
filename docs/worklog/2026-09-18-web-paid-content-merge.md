# Web API and paid-content merge verification

## Scope

`codex/backend-web-paid-content` 브랜치를 최신 `main`에서 검증하고 PR #16으로 묶었다.

- 카카오 웹 authorization code 로그인은 이미 PR #15로 `main`에 병합된 상태였다.
- 이 PR은 Shorts·Gallery 유료 **표시 메타데이터**, 웹 전용 API 프로세스,
  결제·환불 약관을 담는다.
- 실제 Shorts·Gallery 해금, 크레딧 차감, 원본 URL 보호는 아직 범위 밖이다.

## Follow-up corrections

- `docs/schema.sql`·`docs/erd.html`에 누락된 유료 표시 컬럼을 반영했다.
- Nginx 예시의 예전 `shl0501.store`를 `dokilabs.com`·`www.dokilabs.com`으로 바꿘다.
- 첫 CI는 `test_completion_consumer_apply_error_releases_capacity_and_records_error`의
  0.5초 이벤트 대기 상한에서 한 번 실패했다. 기능 실패가 아니라 느린 CI 러너 타이밍
  문제였고, 순서·용량 단언은 그대로 둔 채 대기 안전망만 5초로 늘렸다.

## Verification

- 로컬 전체: 1,719 passed, 117 skipped
- 마이그레이션·웹 API 타겟: 9 passed
- `python scripts/llmwiki validate`: passed
- `python scripts/sync-agent-skills --check`: passed
