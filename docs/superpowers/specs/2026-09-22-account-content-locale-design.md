# Account Content Locale

사용자는 콘텐츠 언어를 계정마다 기억하고, 변경 사항은 새 대화부터 적용하도록 요청했다. 이번 범위는 api-svc의 저장·조회·변경 API와 chat-svc 세션 전달이다. 앱 설정 UI와 콘텐츠 저작은 포함하지 않는다.

## Contract

- `member.content_locale`은 `ko | en | ja`이며 NOT NULL, 기본값은 `ko`다. 기존 회원·게스트도 migration으로 `ko`가 채워진다. 인증 identity와 JWT는 바꾸지 않는다.
- `GET /api/v1/members/me` 응답에 `content_locale`을 추가한다. 로그인 뒤 이 API를 읽으면 기기와 무관하게 저장값을 받는다.
- `PATCH /api/v1/members/me/preferences`는 `{"content_locale":"en"}`을 받아 같은 모양을 반환한다. 인증된 본인만 변경하며 다른 필드·누락·null·허용하지 않은 언어는 422다. 닉네임·생년월일·성별을 다시 보내지 않는다. 기존 onboarding PATCH 계약은 유지한다.
- 계정 설정은 선호 언어다. 캐릭터별 제공 여부와 별개로 `ja`도 저장할 수 있다. 새 세션의 제공 여부는 chat-svc가 검사하며 미제공은 공개 API에서도 `409`, `detail.code=LOCALE_NOT_AVAILABLE`로 전달한다. 한국어 자동 대체는 없다.
- `_open_run`은 기존 ACTIVE run 재사용을 먼저 처리하고, 새 세션을 보낼 때 짧은 DB 세션으로 계정 언어를 읽어 `locale`을 포함한다. 동일한 경로를 쓰는 일반 대화·SSE·오프닝에 모두 적용한다. 재사용하는 run의 언어가 계정 언어와 다르면 2026-10-21 개정에 따라 chat-svc에서 그 run을 새 언어로 전환한 뒤 잇는다.
- 설정 조회 실패·회원 부재는 새 세션 생성을 실패시킨다. 저장값을 모를 때 한국어로 대체하지 않는다. DB 연결은 chat-svc HTTP 호출 전에 반환한다.
- 변경과 생성이 동시에 진행되면 새 run은 생성 직전에 읽은 커밋된 설정을 사용한다. 계정 변경은 기존 run을 종료·교체하지 않는다. 2026-10-21부터는 열린 run에 다음에 진입할 때 같은 run의 locale·voiceId를 새 언어 사본으로 다시 pin한다(ADR-0023 개정). 턴·진행은 유지되고 다음 대사부터 새 언어다.

## Storage and Rollout

`089_member_content_locale`은 `088_stage_intro_panels` 뒤에 컬럼과 허용값 CHECK를 추가한다. 운영 배포 시 migration → api-svc 순서가 필요하며 chat-svc의 locale 지원이 선행되어야 한다. 이번 작업에서는 배포·commit·push를 수행하지 않는다.

## Verification

회원별 격리, 재조회·새 DB 세션의 영속성, 기본값, 잘못된 값과 인증 실패, 기존 프로필 갱신의 설정 보존을 검사한다. 실제 session HTTP body, 기존 run 재사용, 설정 변경 후 새 run, 미제공 409·무폴백, 조회 실패 시 무생성을 검사한다. migration은 fixture가 만드는 disposable PostgreSQL에서 기존 행 backfill·server default·CHECK·down/up 동작을 확인한다.
