# 2026-09-14 · 안드로이드 구글 로그인 — 운영 서버 설정 수정

## 무엇을 바꿨나

`api.shl0501.store` 를 띄우는 `dokilabs-api` 컨테이너에 `GOOGLE_WEB_CLIENT_ID` 를
넣었다. 코드 변경은 없다 — **운영 설정만 고쳤다.**

```
/home/ubuntu/doki-new/compose.api-override.yaml
  api.environment.GOOGLE_WEB_CLIENT_ID = 442075169906-4ndtcsdf….apps.googleusercontent.com
```

## 왜

안드로이드 구글 로그인이 401 `Audience doesn't match` 로 막혀 있었다. 원인은 앱이
아니라 **서버가 둘이고 env 가 달랐던 것**이다.

```
dokilabs-api       IOS=n0u8…      WEB=(비어 있음)   →  받는 audience [n0u8…]
dokilabs-web-api   IOS=(비어 있음) WEB=4ndt…        →  받는 audience [4ndt…]
```

`google_audiences` 는 빈 값을 목록에서 뺀다. 그래서 앱 API 는 **iOS 것 하나만** 들고
있었고, 안드로이드가 어떤 웹 클라이언트 ID 를 보내도 거절당했다. iOS 가 멀쩡했던 것은
그 값이 `config.py` 에 박힌 기본값이라 env 가 없어도 살아 있었기 때문이다.

같은 토큰 하나를 두 주소에 던져 갈렸다(안드로이드 세션 측정).

```
api.shl0501.store       →  401
shl0501.store/web-api   →  200
```

원본 compose(`api-server-deprecated`)는 건드리지 않고 덮어쓰기 파일에 얹었다.

## 지금 진행 중인 것

없다. 안드로이드 로그인 성공까지 확인했다.

## 다음 세션이 알아야 할 것

### `up -d api` 는 migrate 를 끌고 간다 — 운영 DB 가 움직인다

이번에 그걸 못 보고 돌려서 **운영 스키마가 한 칸 올라갔다.**

```
050_payment_legal_retention  →  051_notice_config      (notice, app_config 생성)
```

가산적이라 피해는 없었다(회원 169 · 대화 202 그대로). 다만 **운이 좋았던 것**이지
확인하고 돌린 것이 아니다. 표를 지우거나 컬럼을 옮기는 마이그레이션이 그 자리에
있었으면 결과가 달랐다.

api 만 재시작하려면 한 단어면 된다.

```
docker compose -f docker-compose.yml -f /home/ubuntu/doki-new/compose.api-override.yaml \
  up -d --no-deps api
```

무엇이 적용될지 먼저 보려면:

```
docker compose ... run --rm migrate alembic history -r current:head
```

### 051 에서 멈춘 이유 — 다음엔 안 멈춘다

`doki-new` 체크아웃이 051 까지만 갖고 있어서다. head 는 075 이므로 **그 폴더를
최신으로 당긴 뒤 같은 명령을 돌리면 24 칸이 한 번에 적용된다.** 그중
`058_file_store_service_prefix` 는 **S3 객체 복사가 선행돼야 한다** — 안 하면 미디어가
통째로 깨진다(`CDN_STRIP_KEY_PREFIX` 는 그 사이를 버티는 임시 수단이다).

### 되돌리는 법

```
cp /home/ubuntu/doki-new/compose.api-override.yaml.bak-20260911 \
   /home/ubuntu/doki-new/compose.api-override.yaml
docker compose ... up -d --no-deps api
```

DB 는 되돌릴 이유가 없다. 표 두 개가 늘었을 뿐이고 지우는 쪽이 더 위험하다.

### 아직 안 고친 것 — 운영 JWT_SECRET

```
JWT_SECRET = dokilabs-dev-secret-change-in-production
```

`config.py` 의 `DEV_JWT_SECRET` 그대로다. **레포에 공개된 값**이라 아무 회원의 액세스
토큰이든 위조할 수 있다. 회원 169 명이 있는 서버다.

바꾸면 접속 중인 사용자가 전부 로그아웃된다. 그 한 번의 비용이 유일한 부작용이고,
심사 전에는 처리해야 한다.

### 손대면 안 되는 곳

`dokilabs-web-api` 의 env. 웹 구글 로그인은 원래 정상이었고 이번 건과 무관하다.
두 컨테이너의 audience 를 같게 만들려 들 필요도 없다 — 각자 쓰는 클라이언트가 다르다.
