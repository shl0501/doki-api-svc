# 2026-09-15 · 운영 전체를 원격 main 으로 — DB 3개 마이그레이션과 재배포

## 무엇을 바꿨나

shl0501 운영을 통째로 최신화했다. 코드 변경은 없고 **배포·데이터 작업**이다.

```
api DB      051 → 079  (29칸)          api 코드 9/4 → 9/14, 재시작
chat DB     0001 → 0023 (22칸)         chat 코드 9/4 → 9/14, 이미지 재빌드
voice DB    → 0008                     voice 코드 9/4 → 9/10, 이미지 재빌드
콘텐츠      chat 재발행 (5캐릭터·20챕터·버전45) · 성우 seed (2명·감정14)
사진        소개 장 60장 S3 업로드 + DB 반영
정리        은퇴 컨테이너 3개 제거 (terminal-delivery·presentation·content)
```

끝단 확인: 게스트 → `messages:stream` → draft_delta 스트리밍 → output_ready. 실제 대사가
나오는 것까지 봤다.

백업: `/home/ubuntu/backups/20260915-premigration/` (DB 3개, 마이그레이션 전).

## 왜

결제(066·068·075)를 올려야 포트원 심사를 받는데 alembic 은 건너뛸 수 없어 전체를
가야 했다. 가는 김에 "다 원격 레포로 맞춰라"는 지시로 세 서비스를 함께 올렸다.

## 길에서 만난 것들 — 다음 배포자는 이 순서로 밟게 된다

### 1. 062 preflight: 캐릭터 5·8 의 4번 챕터가 원장에 없었다

`character_clip` 100개가 매달릴 챕터가 없어 전체 트랜잭션이 롤백됐다(alembic 은
기본이 **전체 한 트랜잭션**이다 — 중간 실패 시 아무것도 남지 않는다. 처음에 "061까지
적용됐다"고 오판했다).

수복: 시드의 정본 stage_uid 를 그대로 써서 `character_chapter` 두 줄 삽입.
`turn_limit` 를 NULL 로 두면 052 가 number>3 규칙으로 FREE_CHAT 으로 분류한다.
SQL 은 `backups/20260915-premigration/` 옆에 두었다 (`fix-chapter4.sql`).

### 2. 058 의 S3 전제는 "전량 복사" 대신 두 갈래로 풀었다

```
기존 3,024개   CDN_STRIP_KEY_PREFIX=api-svc/ 를 운영 api 에 켜서 옛 자리를 읽는다
새 60장        업로드할 때 양쪽 접두사에 다 올렸다
```

**켜 둔 접두사 설정은 부채다.** 객체를 전량 새 자리로 옮긴 날
`compose.api-override.yaml` 에서 그 줄을 지운다. 그 전까지 **새 업로드는 반드시
양쪽 자리에** 올려야 한다 — 백오피스 업로드 경로는 이 규칙을 모른다.

### 3. chat 콘텐츠: 옛 발행본을 새 코드가 못 읽는다

`CONTENT_RELEASE_INVALID: published aggregate payload is invalid`. 발행 도구가
`relationship-quest-content` 실행파일에서 `scripts/db_ops/content_release` 모듈로
바뀌었는데 **이미지에 scripts/ 가 안 들어간다.** 서버 체크아웃을 마운트해 돌렸다.

```
docker compose ... run --rm --no-deps \
  -v /home/ubuntu/doki-new/chat-svc/scripts:/app/scripts:ro \
  chat-content python -m scripts.db_ops.content_release publish
```

### 4. inline 모드가 compose 에 빠져 있었다

코드 기본값은 worker 인데 배포 계약(deploy/roles.yaml)은 inline 이다. 설정이 없으니
접수된 잡이 큐에 쌓이기만 했다(186개 READY 방치 — 이건 옛 백로그이기도 하다).
`compose.prod-override.yaml` 의 chat-api 에 `GENERATION_EXECUTION_MODE: inline` 을
박았다.

### 5. compose 의 은퇴 서비스가 up 을 중간에 죽인다

`terminal-delivery-worker` 실행파일이 새 이미지에 없어 `up -d` 가 그 지점에서
**중단**됐고, 그 바람에 chat-api 가 Created 로 멈춰 있었다(잠깐 대화 전면 중단).
compose.yaml(api-server-deprecated 쪽)에서 은퇴 서비스 정의를 지워야 재발하지
않는다 — 이번엔 컨테이너만 제거했다.

### 6. 명령 이름 변경 두 건

```
seed-voice-actors.mjs → seed-voices.mjs      (voice, compose 정의도 낡음)
relationship-quest-content → scripts.db_ops.content_release
```

## 아직 안 된 것

```
오프닝(첫 마디) 음성    voice-svc/ 접두사에 mp3 가 0개 — 사람이 올린 적이 없다.
                        seed-openings 는 객체가 있어야 의미가 있다
gateway                 재빌드는 됐지만 컨테이너는 10일째 것(변경이 CI 파일뿐이라 무해)
backoffice              서버에 없다. 로컬 도구로 쓰는 중 — 올릴지는 별도 결정
옛 백로그               chat generation_jobs 186 READY · api chat_stream_turn 168 pending
                        새 요청과 무관하지만 언젠가 청소 대상
결제 env                PORTONE_* 전부 비어 있음 — 계약 후 채우면 그날로 열린다
```

## 되돌리는 법

```
DB       pg_restore < /home/ubuntu/backups/20260915-premigration/*.dump
         단, 057·060·062 이후 새로 쌓인 데이터는 잃는다
코드     git -C /home/ubuntu/doki-new/<repo> checkout <옛 커밋> + 재빌드/재시작
env      compose.*-override.yaml 에서 추가한 줄(GENERATION_EXECUTION_MODE ·
         CDN_STRIP_KEY_PREFIX)을 빼고 다시 up
```

## 추기 (2026-09-16) — 비밀값 교체에서 발견한 우선순위 함정

OpenAI 키를 갈면서 확인했다. chat·voice 컨테이너의 환경변수는 **compose 프로젝트
옆의 숨은 `.env`**(`api-server-deprecated/services/.env`)가 정본이다.

```
compose.yaml 인라인   OPENAI_API_KEY: ${OPENAI_API_KEY:-}   ← 이게 이긴다
그 변수의 출처         services/.env (compose 가 자동으로 읽는 프로젝트 .env)
env_file 로 걸린 파일  /home/ubuntu/doki-new/.env/prod/*/.env  ← 져서 장식이 된다
```

그래서 비밀값 교체 절차는 둘이다: **`services/.env` 를 바꾸고 `--force-recreate`**.
compose 는 env 파일 내용 변경을 감지하지 못하므로 force 없이는 "Running" 으로
지나간다. 포트원 키(`PORTONE_*`)를 채울 때 같은 자리를 밟는다.

같은 날 마무리: 운영 credit_package 4행 seed(가격 0=미정, 계약 후 UPDATE),
오프닝 음성 복구(dev 에서 mp3 17개 복사 + seed 15행 + VOICE_SERVICE_TOKEN 배선),
로컬 voice 재빌드(9/4 이미지가 /openings 이전 코드였다).
