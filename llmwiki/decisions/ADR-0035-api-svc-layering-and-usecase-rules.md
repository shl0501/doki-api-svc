---
schema_version: "llmwiki-1.0"
id: "ADR-0035"
type: "decision"
title: "api-svc Layering and Use-case Rules"
description: "One entry per record or state change, routes that neither read nor write the DB, services free of the web layer, use cases that own transactions, one error handler, injected clients, one DB clock, conditional state transitions and unique-key idempotency, with one lock order and an expand/contract rule for migrations"
status: "draft"
owners:
  - "TBD"
tags:
  - "architecture"
  - "layering"
  - "usecase"
  - "transaction"
  - "migration"
applies_to:
  - "app/api"
  - "app/services"
  - "app/models"
  - "alembic/versions"
source_refs:
  - kind: "raw"
    path: "llmwiki/raw/2026-11-04-api-svc-structure-unification.md"
  - kind: "test"
    path: "tests/migrations/test_expand_contract.py"
  - kind: "test"
    path: "tests/test_route_guard_contract.py"
  - kind: "test"
    path: "tests/test_error_boundary_rules.py"
related_docs:
  - "ADR-0006-pragmatic-layered.md"
  - "ADR-0005-opaque-cursor.md"
  - "ADR-0026-app-settings-store.md"
  - "ADR-0034-trade-party-and-withdrawal-retention.md"
  - "../raw/2026-11-04-api-svc-structure-unification.md"
verification: "corroborated"
created_at: "2026-11-04"
updated_at: "2026-11-06"
---
# Context

api-svc 구조 점검(기능 27 × 축 18)은 같은 일을 기능마다 다른 꼴로 하는 자리를 모았고, 사용자가 2026-11-04 축마다 통일 방향을 확정했다. 기준은 일관성·확장성·정합성·기능적합성과 「예외가 줄어드는 쪽」이다. 원문 근거는 [raw](../raw/2026-11-04-api-svc-structure-unification.md)에 있다.

이 문서는 그 방향을 규칙으로 적는다. 지금 코드는 아직 이 규칙을 다 따르지 않는다. 축 하나 = PR 하나로 고치며, 각 축 PR 은 검사를 넣을 때 지금 어긋난 자리를 허용 목록에 담고 같은 PR 안에서 0 으로 줄인다. 그래서 이 문서는 `draft` 이고, 마지막 축 PR 이 병합될 때 `current` 로 올리며 [ADR-0006](ADR-0006-pragmatic-layered.md) 을 `superseded` 로 내린다.

# Decision

## R0 — 같은 기능은 입구 하나 (전 기능)

같은 기록을 세우거나 같은 상태로 바꾸는 길이 둘 이상이면 함수 하나로 모으고, 모든 길이 그 함수를 부른다. 한쪽에 규칙을 덧대지 않는다. 같은 DB 를 쓰는 다른 레포(백오피스·배포 잡)도 범위다.

## X1 — 라우트의 DB 직접 접근

라우트는 조회·저장을 하지 않는다.

## X2 — 서비스의 웹 의존

서비스(공용 모듈 포함)는 `fastapi`·`starlette`·`app.api` 를 import 하지 않는다. 실패는 업무 예외로 던진다.

## X3 — 외부 의존 접근

외부 클라이언트는 진입점이 만들어 유스케이스에 주입한다. 클라이언트를 만드는 곳은 `app/clients.py` 하나이고, 진입점(앱 lifespan·워커 main·운영 CLI·스크립트 main)이 그것을 부른다. 모듈 전역 클라이언트와 호출마다 새로 만드는 클라이언트는 두지 않는다. 하위 서비스 엔드포인트마다 계약 테스트를 둔다. 계약은 api-svc 가 정본(`tests/contracts/downstream/`)으로 갖고, 하위 서비스는 그 복사본을 자기 앱에 대조한다(`docs/downstream-contracts.md`). 요청 시한은 클라이언트를 만들 때 싣는다. 같은 상대에 시한이 다른 호출은 전송(연결 풀) 하나를 함께 쓰는 클라이언트를 시한마다 둔다. 호출 자리의 시한은 남은 예산으로 줄일 때만 쓴다. `tests/test_external_clients_contract.py` 가 이 규칙을 센다.

## X4 — 도메인 표현

서비스 밖으로 ORM 을 내보내지 않는다.

## X5 — 규칙 위치

판정은 전부 유스케이스 안에 둔다. 노출 규칙마다 함수 하나를 두고 모든 엔드포인트·워커가 그 함수를 부른다. 클라이언트에만 있던 전제는 서버가 지킨다.

## X6 — 도메인 경계

남의 표 쓰기는 주인 공개 함수로만 하고, 남의 `_` 이름은 쓰지 않는다. 탈퇴·파기도 각 주인의 공개 삭제 함수를 차례로 부른다. 도메인을 넘는 FK 는 모두 RESTRICT 다(같은 도메인 안 FK 는 CASCADE 허용). 계약 테스트는 「도메인을 넘는 FK 를 가진 표마다 주인 삭제 함수가 있고, 탈퇴·파기가 그 함수를 부른다」를 대조한다. 거래 기록 → party 구조([ADR-0034](ADR-0034-trade-party-and-withdrawal-retention.md))는 유지한다.

## X7 — 입력 검증

모양은 요청 스키마(422), 뜻은 유스케이스 한 곳이 검사한다. 커서는 공용 해독 함수 하나가 꼴까지 검사해 업무 예외 400 을 낸다([ADR-0005](ADR-0005-opaque-cursor.md) Amendment 2026-11-04).

## X8 — 인증·권한

인증 의존성은 짧은 세션으로 확인하고 닫는 것 하나다. 회원 확인·dev 회원 만들기는 `auth` 유스케이스를 부른다. 게스트·익명 허용은 그 의존성의 인자, 소유 확인은 유스케이스다. 무인증 쓰기는 정본 목록 `app/api/route_guards.py` 로 두고 계약 테스트 `tests/test_route_guard_contract.py` 가 앱 라우트 표와 대조한다. 막는 장치는 WAF 한 계층에 두기로 했으나 dev WAF 는 보류다(사용자 결정, 2026-11-04). 콜백·내부·관리 경로는 경로별 토큰·서명을 한 의존성으로 확인하고, 같은 목록과 테스트가 그 의존성이 붙어 있는지 고정한다. 서명·토큰을 통과하지 못한 콜백은 그 의존성이 돌려보내고 행을 남기지 않는다.

## X9 — 트랜잭션 경계

`usecases.py` 맨 위 함수만 `db_work_session` 으로 세션을 열고 확정한다. 라우트·워커는 usecases 만 부른다. 외부 호출 동안 트랜잭션을 열어 두지 않는다. 잠금 순서는 아래 「잠금 순서」를 따른다. GET 은 쓰지 않는다.

## X10 — 에러 → HTTP 응답

업무 예외는 모두 `app.errors.DomainError` 하위다(`status_code`·`code`). HTTP 응답으로 바꾸는 곳은 전역 처리기 한 곳(`app.services.observability.error_code.install_error_handlers`, `main.py`·`web_main.py` 가 등록)이다. 라우트는 except 로 예외를 HTTP 로 바꾸지 않는다. 401 의 `WWW-Authenticate` 헤더도 처리기가 붙인다.

응답 본문은 `{"code", "message", <추가 칸>, "detail"}` 이다. `detail` 은 옛 앱이 읽던 값(문장 또는 `{code, ...}` 사전)을 그대로 싣는다. 앱이 문자열로 읽는 곳은 앱과 같이 `code` 로 바꾸고, 앱이 모두 옮긴 뒤 축소 단계에서 `detail` 을 지운다.

**외부 콜백.** 인증을 통과했고 다시 받아도 결과가 같은 실패(4xx `DomainError`)이면 그 알림을 「처리 못 한 알림」(`unprocessed_callback`) 행으로 남긴 뒤 2xx 로 받는다. 다시 받으면 결과가 달라질 수 있는 실패(설정 없음·DB 오류·외부 조회 실패 — 5xx `DomainError` 와 그 밖의 예외)는 5xx 로 돌려 재전송을 받는다. 스토어 결제 보류(`PURCHASE_PENDING`)도 결과가 달라질 실패라 409 그대로 돌려 재전송을 받는다(`DomainError.retryable`). 서명·토큰 검증은 X8 의 경로별 확인 의존성이 콜백 처리보다 먼저 하고, 통과하지 못한 알림은 행을 남기지 않고 4xx 로 돌려보낸다(포트원 401, 애플 400, 구글 RTDN 401). 포트원 웹훅은 처리가 끝난 시각(`payment_webhook.processed_at`)이 빈 수신만 재전송 때 다시 처리한다. chat-svc 가 부르는 내부 콜백(`/internal/chat-stream/turns/terminal`)은 이 규칙을 쓰지 않는다 — 상태 코드가 chat-svc 와의 계약이다. 오퍼월 포스트백(`/api/v1/offerwall/{provider}/postback`)은 영구 실패를 「처리 못 한 알림」 행으로 남기되 4xx 를 그대로 돌려준다 — 오퍼월은 성공 응답을 지급 완료로 읽어 회원에게 보여 주기 때문이다([Credit Commerce Domain](../domains/credit-commerce.md)).

## X11 — 설정값 읽기

[ADR-0026](ADR-0026-app-settings-store.md) Amendment 2026-11-04 를 따른다.

## X12 — 외부 호출 재시도·타임아웃

요청 경로는 설정 시한으로 한 번만 보낸다. 요청이 상대에게 닿은 뒤에는 요청 경로에서 다시 보내지 않는다. 다시 보내기는 클라이언트(같은 멱등 키)나 워커가 맡는다. 연결 수립 재시도는 이 규칙 안이다. 외부 호출은 비동기 클라이언트로만 하고, 용량 레인은 부르는 자리에서 명시한다.

## X13 — 응답 스키마 조립

라우트가 결과 객체를 응답 모델로 옮긴다. T7(기본값 0·`exclude_unset` 0, 기계 검사)을 지킨다. dict 응답과 SSE 오류에도 모델을 둔다.

## X14 — 로깅·요청 문맥

1. request id 는 contextvar 하나에서 로그 포매터가 모든 로그 줄에 싣는다. 내부 서비스 호출에는 헤더로 넘기고, 바깥 업체 호출은 그 호출의 로그 줄로 충분하다.
2. 클라이언트가 바꿀 수 있는 값은 덜 주는 쪽으로만 쓴다.
3. 판정 함수는 문맥 값을 인자로 받고, 워커는 저장된 값으로 부른다.
4. 개인정보 로그는 0, 실패를 접는 곳은 원인을 로그로 남긴다.

## X15 — 시간·타임존

저장·비교하는 시각은 DB 시계 하나에서 얻는다. 현지 날짜는 시간대를 받는 도우미 하나로 구한다. 경과 시간(시한)은 범위 밖이다.

## X16 — 상태 전이

모든 상태 칸은 조건부 UPDATE 로 바꾸고, 0행이면 업무 예외다. 임대는 상태와 함께 대조한다. 같은 상태로 가는 길은 전이 함수 하나를 지나 같은 기록을 남긴다(`close_call` 포함). 새 행 삽입은 범위 밖이다.

## X17 — 멱등성

돈이 움직이거나 행을 만드는 쓰기는 유일 제약 키를 갖고, 충돌하면 같은 결과를 낸다. 클라이언트 키는 서버 키의 한 칸이다. 덮어쓰기는 키를 두지 않는다.

## X18 — 페이지네이션

[ADR-0005](ADR-0005-opaque-cursor.md) Amendment 2026-11-04 를 따른다.

## 잠금 순서

한 트랜잭션 안의 잠금 순서는 「회원·당사자 → pair → 업무 행 → 지갑 → lot·권한 행」이다. 회원·당사자 행은 탈퇴와 같은 순서가 되도록 맨 앞에서 잡는다. 업무 행은 그 상태가 돈을 움직일지 정하는 행이다(주문·통화·신청·구독, 이용권 `member_call_allowance` 포함). 미리 잠글 업무 행이 없는 일은 지갑이 첫 잠금이 되며, 이것도 같은 순서의 한 경우다. 가격을 읽는 공유 잠금은 지갑 뒤여도 된다.

## 확장·축소 마이그레이션

배포는 migrate 잡이 먼저 돌고 그 뒤 서비스가 롤링으로 교체되므로, 그 사이 구이미지가 새 스키마 위에서 돈다. 구이미지를 깨는 변경은 확장 단계와 나눠 별도 릴리스(축소 단계)로만 넣고, 파일 안에 「구이미지가 더는 읽지 않는다」는 확인을 `contract-step:` 한 줄로 남긴다. 검사(`tests/migrations/test_expand_contract.py`)는 컬럼·테이블 drop, rename, 기본값 없는 NOT NULL 추가·타입 변경에 더해 `drop_constraint`·`create_foreign_key`·`create_unique_constraint`·unique index·`DELETE` 를 `contract-step:` 없이 넣지 못하게 한다(기준선 이후 파일만 본다).

# Consequences

- 축마다 줄어드는 허용 목록 검사가 생긴다. 검사를 넣은 뒤 다른 PR 이 새 어김을 만들면 그 검사가 실패한다.
- [ADR-0006](ADR-0006-pragmatic-layered.md) 의 R1·R3·R4·R5 는 이 문서로 옮겨 온다. 이 문서가 `current` 가 될 때 ADR-0006 은 `superseded_by: ADR-0035` 가 된다.
- [ADR-0004](ADR-0004-denormalized-counters.md) 의 「동시 중복 요청은 500 이 될 수 있다」는 X17 축 PR 이 고친다.

# Reconsider When

- 축 PR 이 그 축 규칙을 코드에 넣다가 규칙이 덮지 못하는 경우를 만날 때. 규칙에 예외를 덧대지 않고 이 문서를 고친다.

# Verification

- 이 문서는 아직 검사로 뒷받침되지 않는다. 축 PR 마다 그 축의 검사를 넣고 이 절에 적는다.
- 확장·축소: `tests/migrations/test_expand_contract.py`.
- X10: `tests/test_error_boundary_rules.py`(처리기 밖 `HTTPException` 0, `DomainError` 하위가 아닌 업무 예외 뿌리 0, 라우트 except → HTTP 변환 0), `tests/test_domain_error_handler.py`(응답 꼴·401 헤더), 콜백 규칙은 `tests/routes/test_payments_api.py`(포트원)·`tests/routes/test_payments_iap_api.py`(애플)·`tests/services/test_google_subscriptions.py`(RTDN).
