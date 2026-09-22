# dev 배포가 091_terms_localization 에서 막혀 있다

## 상황

PR #30(스테이지 인트로 사진 5차 + 쇼츠/게시물 등록) 머지 후 dev 배포가
`alembic upgrade head` RunTask 에서 exit 1 로 중단됐다(deployments run 35767500634).
마이그레이션 우선 설계라 **서비스는 구버전 그대로 서빙 중 — 사용자 영향 없음**.

실패 지점은 내(콘텐츠) 변경이 아니라, 같은 main 에 실려 있던 법무 다국어
마이그레이션(089~092) 중 **091_terms_localization 의 가드**로 추정된다:

- 가드 A: `terms_document` 에 locale/jurisdiction 중 **하나만** 있으면
  "partial localization schema" RuntimeError — 오늘 같은 digest 배포가 여러 번
  돌았으므로, 앞선 시도가 컬럼 하나만 추가하고 죽었으면 이후 전부 여기서 막힌다. (유력)
- 가드 B: (doc_key, version, locale, jurisdiction) 중복 행 — 공개 `/api/v1/terms`
  기준으로는 중복이 없으나 비활성/과거 행은 보이지 않아 배제 못 함.

## 확인 방법 (dev DB 접근 필요 — 이 세션은 CloudWatch/DB 접근 수단이 없음)

```sql
SELECT column_name FROM information_schema.columns WHERE table_name='terms_document';
SELECT version_num FROM alembic_version;
SELECT doc_key, version, count(*) FROM terms_document GROUP BY 1,2 HAVING count(*)>1;
```
또는 CloudWatch 의 migrate RunTask 로그에서 RuntimeError 메시지 확인.

## 해소되면 자동으로 따라오는 것

배포 잡이 전부 멱등이라 다음 성공 배포에서 한 번에 반영된다:
- stage-intro-panels: 지안 1단계 새 사진 5컷 + (3단계 컨셉 칸 삭제는 DB 무관)
- content-media(신설 잡): 지안 쇼츠·게시물("계획에 없던 산책") 등록
- S3/CDN 자산은 이미 업로드 완료 상태다.

## 다음 세션이 알아야 할 것

- 가드 A 라면: dev 의 terms_document 에서 부분 적용된 컬럼을 확인하고, 091 이
  부분 스키마를 **복구 채택**하도록 고치거나(빠진 한쪽만 추가), 수동으로 남은
  컬럼을 맞춘 뒤 재배포. 가드 자체를 지우지는 말 것(의도된 안전장치).
- 쇼츠/게시물 신규 등록은 이제 `scripts/load_content_media.py` ENTRIES 가 정본.
  시드 번들에 행을 직접 더하면 dev-media-review 분할 번호가 밀린다(가드 테스트 있음).
