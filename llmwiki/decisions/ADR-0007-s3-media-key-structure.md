---
schema_version: "llmwiki-1.0"
id: "ADR-0007"
type: "decision"
title: "S3 / CDN Media Key Structure — Character-Scoped, Immutable, DB-Filtered Access"
description: "Character-scoped S3 key layout with UUID asset folders and immutable keys; access controlled by DB filtering, CloudFront signed URLs deferred"
status: "draft"
owners:
  - "TBD"
tags:
  - "decision"
  - "media"
  - "storage"
applies_to:
  - "app/services/storage"
  - "app/models/media"
  - "app/api/routes/admin.py"
source_refs:
  - kind: "human"
    ref: "S3 구조 설계 대화 2026-07-15 — 모든 영상이 캐릭터 종속이라는 전제 확정, public/private 분리 불필요 결정"
related_docs:
  - "ADR-0003-erd-v2-restructure.md"
  - "ADR-0006-pragmatic-layered.md"
verification: "inferred"
created_at: "2026-07-15"
updated_at: "2026-10-29"
review_after: "2027-01-15"
---
# Context

backend2의 모든 미디어(쇼츠·갤러리·프로필·반응 영상·대화 첨부·통화)는 특정 `character`에 종속된다. 캐릭터에 묶이지 않는 전역 미디어는 현재 도메인에 존재하지 않는다. 저장은 S3, 공개 서빙은 CloudFront(OAC, 버킷 비공개)로 이미 구성돼 있고, 논리 미디어 단위 `media`와 그 변형 `file_store`(원본·썸네일 등)로 스키마가 나뉜다. 크레딧·결제 도메인이 있어 일부 미디어는 결제자에게만 노출돼야 한다.

# Problem

S3 object key를 어떤 규칙으로 배치할지, 그리고 결제 기반 접근 통제를 어디서 할지 정해야 한다. 조회의 진실은 DB(`file_store.key`)에 있으므로 key 구조는 lookup용이 아니라 운영·CDN 캐시·수명주기를 위한 정리다.

# Decision Constraints

- 조회 진실은 `file_store.key`(DB)다. S3 경로는 재구성 가능한 보조 정리이지 primary index가 아니다.
- CloudFront가 옛 객체를 최대 24h 캐시하므로 같은 key 덮어쓰기는 stale을 유발한다.
- 순차 DB PK를 URL로 노출하면 열거·추정 위험이 있다.
- S3 직접 접근은 차단돼 있으나, CloudFront 배포는 공개다 — URL을 아는 누구나 인증 없이 object를 가져갈 수 있다.

# Decision

S3 key를 다음 규약으로 배치한다.

```
api-svc/characters/{characterId}/{category}/{assetId}/{variant}.{ext}
```

- `api-svc/` — 서비스 최상위 접두사(2026-09-07, infra v3/006). 환경의 미디어 버킷은 하나이고 서비스는 버킷이 아니라 최상위 접두사로 갈린다. 접두사는 **쓰는 주체가 아니라 그 객체의 메타데이터(`file_store`)를 소유한 서비스** 이름이다 — 백오피스가 올려도 행의 주인은 api-svc이므로 `api-svc/`다. voice-svc의 TTS 자산은 같은 버킷의 `voice-svc/` 아래에 있고 CDN으로 공개되지 않는다. 코드에서는 `storage.s3.SERVICE_PREFIX` 상수와 `service_key()`가 만들고, `put_bytes`는 이 접두사 밖 키를 거부한다.
- `characters/{characterId}` — 서비스 안의 1차 분할. 모든 미디어는 캐릭터 종속이므로 캐릭터가 소유 경로가 된다.
- `category` — 용도. `shorts` | `gallery` | `profile` | `reactions` | `chat` | `calls`.
- `assetId` — 논리 미디어 1건당 UUID hex 폴더. DB `media.id`가 아니라 UUID를 쓴다.
- `variant` — `file_store.variant_type`이 곧 파일명. `original` | `thumb` | `preview` | `hls/…`.

동반 enum 표준:

- `media.media_type`: `image` | `video` | `audio`.
- `character_media.usage_type` / `category`: 위 category 값과 일치시킨다.
- `file_store.variant_type`: 위 variant 값.

접근 통제: 결제·권한에 따른 노출은 **DB 필터링**으로 한다. 백엔드가 자격 있는 사용자에게만 CDN URL을 반환하고, UUID key라 URL은 추측 불가하다. path 기반 `public`/`private` 분리와 CloudFront signed URL은 **도입하지 않는다**(아래 Reconsider When 참고).

불변 key 원칙: 한번 올린 object는 덮어쓰지 않는다. "수정"은 새 `assetId`로 업로드하고 DB 포인터를 교체한 뒤 옛 object를 삭제한다. 따라서 `assetId` 폴더가 사실상 버전 경계이며 CloudFront invalidation이 불필요하다.

예시:

```
api-svc/characters/42/shorts/8f3a…c2/original.mp4
api-svc/characters/42/shorts/8f3a…c2/thumb.jpg
api-svc/characters/42/gallery/1b90…7d/original.jpg
api-svc/characters/42/profile/aa10…e1/avatar.jpg
api-svc/characters/42/reactions/greeting/original.mp4
api-svc/characters/42/chat/room-551/9c22…af/original.jpg
api-svc/tts/{voice}/{digest}.mp3                      # 캐릭터 무관 TTS 캐시 — DB 행 없음, 같은 서비스 접두사. 2026-10-29 부터 새로 쓰지 않는다(CONTRACT-0001 은퇴)
```

# Decision Rationale

- 캐릭터 1차 분할은 "모든 미디어가 캐릭터 종속"이라는 도메인 불변식을 경로가 그대로 표현하고, 캐릭터 단위 용량 집계·일괄 정리·lifecycle rule을 prefix로 걸 수 있게 한다.
- `assetId` 폴더 아래 variant를 형제로 두면 `media`(논리 단위) → `file_store`(변형 N개) 스키마와 1:1로 맞아, 한 미디어의 원본·썸네일·스트리밍본이 한곳에 모인다.
- UUID는 순차 PK 노출·열거를 막고 업로드 순서 의존(먼저 DB insert 후 key 확정)을 없앤다. 현행 `app/services/storage`의 UUID key 생성과도 일관된다.
- DB 필터링으로 접근 통제를 두는 이유: path 기반 `public`/`private` 분리는 그 자체로 아무것도 강제하지 않는다. CloudFront가 viewer를 인증하려면 signed URL을 켜야 하는데, 지금 도입하지 않으므로 prefix를 나눠도 기능이 없다. 결제 통제는 "누구에게 URL을 주는가"(DB 필터링) 수준이면 현재 요구에 충분하다.
- 불변 key는 CDN stale·invalidation 비용을 구조적으로 제거한다.

# Alternatives Considered

- 폴더 id로 DB `media.id`를 사용.
- `{public|private}/…` 접근 등급을 top-level로 분리하고 `private`에 CloudFront signed URL을 강제.
- 캐릭터가 아닌 미디어 타입(`shorts/…`, `gallery/…`)을 1차 분할로.
- 원본 파일명을 key로 사용(현 flat `media/{uuid}.ext` 유지 포함).

# Why Alternatives Are Not Selected Now

- `media.id` 폴더는 순차 ID 노출과 "insert 후 key 확정" 순서 의존을 만든다. 경로 가독성 이점은 DB 조회로 대체 가능해 UUID가 낫다.
- path 기반 tier 분리는 signed URL을 도입해야만 실효가 있다. 지금은 S3 직접 접근이 막혀 있고 URL이 UUID라, 결제 노출은 DB 필터링으로 충분하다. tier를 미리 나눠도 강제력이 없고 규약만 복잡해진다. signed URL이 필요해지는 시점에 도입한다.
- 미디어 타입 1차 분할은 도메인 불변식(캐릭터 종속)을 흐리고 캐릭터 단위 정리를 어렵게 한다.
- 한글 원본 파일명은 macOS의 NFD 정규화로 인코딩·키 불일치(같은 글자, 다른 byte) 문제를 일으킨다(대화에서 실제 관측).

# Evidence

- 스키마: `shorts.character_id`·`gallery.character_id`·`character_media.character_id`·`video_chatting.character_id` 직접 종속, `chatting_media`는 `chatting_room.character_id`로 간접 종속. `media`(논리)–`file_store`(변형) 분리와 `file_store.length`(재생시간) 필드.
- 구성: CloudFront OAC + 버킷 Block Public Access, CDN 도메인으로만 공개 읽기(대화에서 200/403 확인). CloudFront는 signed URL 미설정 시 URL 보유자 모두에게 공개.
- 버킷·CDN은 **환경별로 하나씩** 있고 terraform이 만든다 — 버킷 `dokilabs-influencer-<env>-media`(infra `modules/asset-store`, 10-data), CDN + `cdn.<domain>` 별칭(`modules/static-cdn`, 20-platform `media-cdn.tf`). 근거는 infra `docs/decisions/v3/005-media-layer-back-in-terraform.md`.
  - 그전에는 dev·prod가 `dokilabs-media-prod` 한 벌을 공유했고 CDN이 terraform 밖이었다. 그래서 CORS 설정이 선언될 자리가 없어 브라우저의 `fetch()`가 조용히 막혀 있었다(웹의 통화 클립 캐시가 100% 미스).
  - `dokilabs-media-prod`는 레거시 backend2(`api.shl0501.store`, 출하된 iOS Release가 보는 스택)가 쓰는 버킷으로 코드 밖에 남는다. 이름에 `-prod`가 붙어 있지만 terraform의 prod 환경이 아니다.
- CORS: 엣지가 전부 답한다 — CloudFront 응답 헤더 정책(ACAO `*`, `GET/HEAD/OPTIONS`, `origin_override = true`)이 실제 응답에 헤더를 얹고, viewer-request CloudFront Function이 프리플라이트(OPTIONS)에 204를 직접 돌려준다. 버킷에는 CORS 구성이 없다(의도 — S3는 엣지가 모르는 정보가 없고, 두면 권위가 둘이 되어 어긋날 때 프리플라이트만 조용히 403). `origin_override`가 필수다 — 캐시 정책(CachingOptimized)이 `Origin`을 캐시 키에 넣지 않으므로 엣지가 응답 시점에 덮어써야 캐시 히트에도 ACAO가 붙는다. 근거는 infra `docs/decisions/v3/005`.
- `CDN_BASE_URL`은 배포의 기본 도메인이 아니라 `cdn.<domain>` 별칭으로 조립한다. 원래는 응답 URL 일부가 DB에 저장되던 시절(`character_stage.opening_audio_url`, 2026-09-07 057에서 삭제)의 필수 조건이었고, 지금은 DB에 절대 URL이 하나도 없어 안정성 선호다 — 클라이언트 캐시·외부에 남은 링크가 배포 재생성에 죽지 않게 별칭을 유지한다.
- 현행 코드: `app/services/storage/s3.py`의 `service_key()`가 `api-svc/` 접두사를 붙인 key를 만들고 `put_bytes`는 그 접두사 밖 key를 거부한다. `public_url`이 `CDN_BASE_URL` 기준으로 공개 URL을 합성. 자격은 배포에서 태스크 역할(infra가 `api-svc/*`에만 Put/Get, ListBucket은 같은 접두사 조건)이고 정적 키는 로컬·S3 호환 스토리지용이다. 관리자 업로드(`upload`/`list_assets`/`delete_asset`)는 백오피스 레포로 이관됐고 같은 `service_key`로 키를 만든다.
- 버킷 안 배치(infra v3/006): `api-svc/`(CDN 공개), `voice-svc/tts-assets/…`(비공개, voice-svc가 프록시), `voice-svc/public/openings/<uuid>.mp3`(CDN 공개 — 저작 오프닝, voice-svc `opening_assets` 소유, v3/006 §D2). 옛 루트 배치 `characters/`·`tts/`와 별도 TTS 버킷은 2026-09-07 이동 뒤 삭제됐다. 레거시 `dokilabs-media-prod`만 옛 루트 배치를 유지한다(읽기 전용, `infra/scripts/sync-media-bucket.sh`가 `api-svc/`로 매핑해 복사).

# Accepted Downsides And Technical Debt

- 관리자 업로드 API(`POST /api/v1/admin/characters/{character_id}/media`)는 이 규약(`api-svc/characters/{characterId}/{category}/{assetId}/original.{ext}`)을 따른다. 다만 아직 DB(`media`/`character_media`/`file_store`)에 연결하지 않고 S3 prefix listing만으로 CRUD한다. 실제 앱 피드(`shorts`/`gallery`)에 노출하려면 업로드 시 DB row를 만들어 연결하는 확장이 필요하다.
- 관리자 UI(HTML)는 백엔드에서 제거했다. 관리자 화면은 프론트엔드가 이 API를 소비해 구현한다.
- DB 필터링은 "누가 URL을 받는가"만 통제한다. 한번 유출된 CDN URL은 해당 object가 삭제될 때까지 인증 없이 접근 가능하다. 이 리스크를 감수한다.
- 경로만으로는 어떤 `media`인지 알 수 없어(UUID) 운영 시 DB 조회가 필요하다. 의도된 tradeoff다.
- "key가 진실" 원칙의 예외는 이제 없다. 옛 예외였던 `character_stage.opening_audio_url`(조립된 절대 URL 저장, 옛 `scripts/build_opening_audio.py`)은 2026-09-07 057 마이그레이션에서 `opening_line`·`opening_audio_line`과 함께 삭제했고, 카탈로그 응답 `stages[].opening`/`opening_audio`와 적재 시 재호스팅 장치(`scripts/seed.py` `CDN_URL_COLUMNS`, 053의 역할)도 같이 은퇴했다. 첫 마디(문장·소리)의 정본은 chat-svc 챕터 콘텐츠(`chapterDefinition.opening`의 `text`·`openingAssetId`) 하나이며, api-svc는 `opening:stream` 중계 시 `output_ready.audioUrl`을 조립해 내보낼 뿐 저장하지 않는다.
- `openingAssetId`(2026-09-07 이름 변경 전 `audioRef`. chat-svc 4c968fff dev 배포 확인 뒤 api-svc의 옛 이름 폴백은 제거했다 — `sse.py` `opening_asset_id_of`는 새 이름만 읽는다)는 2026-09-07 D2(infra v3/006 §D2)부터 **voice-svc 오프닝 발행 기록 UUID**다. 객체(`voice-svc/public/openings/<uuid>.mp3`)와 그 행(`opening_assets` — 0007부터 합성 자산 `tts_audio_assets` source=opening 을 `asset_id`로 참조하는 발행 기록이고, 소리는 `POST /tts/openings` 가 일반 발화와 같은 파이프라인으로 만든다)은 voice-svc 소유이고, api-svc는 `app/services/chat_stream/opening_audio.py`(`OpeningAudioResolver`)가 voice-svc `GET /api/v1/openings/:id`로 `object_key`를 받아 `public_url`로 조립한다(성공은 프로세스 캐시, 실패는 `audioUrl: null`로 강등 — 오프닝을 깨지 않는다). 옛 배치의 객체 키(`api-svc/characters/<id>/openings/stage-<n>.mp3`)는 2026-09-07 객체 삭제와 함께 더 이상 조립하지 않는다 — D2 이전 run의 스냅샷이 그 모양을 내면 `audioUrl: null`(자막만)이다(옛 run은 폐기 대상, 사용자 결정). 이 서비스 접두사 밖의 키를 CDN 주소로 만드는 유일한 자리이며, 그 접두사는 CDN 정책이 명시적으로 연 `voice-svc/public/*`뿐이다.
- 2026-09-17: 저작 첫 마디의 CDN mp3 경로 자체를 폐지했다. chat-svc 는 `openingAssetId` 를 더 내지 않고
  (콘텐츠 정본은 `opening{text}`), api-svc 의 `OpeningAudioResolver`·`audioUrl` 덧씌우기·`voice-svc/public/
  openings/` 접두사 의존이 사라졌다. 첫 마디는 다른 턴처럼 voice-svc 발화 발행으로 회선에 나가고, voice-svc 가
  (voice_id, 문장) 으로 발행본을 찾아 합성 대신 흘린다. 다시 듣기는 전달 원장 경로 하나다(CONTRACT-0003).

> ⚠️ Contradiction: 이 문서의 접근 통제 전제("key는 추측 불가한 UUID", "URL 보유자 전원 공개 수용")는
> 2026-10-08 실측에서 깨져 있었다 — 새 콘텐츠의 폴더는 내용 해시이고, 흐린 사본이 원본과 같은 폴더에
> 있으며, 일부 폴더는 읽히는 이름이다. [ADR-0032](ADR-0032-signed-media-urls-and-access-class-keys.md)가
> 접근 통제를 서명 주소로, key 구조를 `public/`·`protected/` 로 바꾸기로 했다. key 구조 이전이 끝나기
> 전까지 `file_store.key` 의 실제 모양은 이 문서의 규약이다.

# Must Preserve

- `file_store.key`(DB)가 조회의 진실이다. S3 경로 규약을 바꿔도 이 원칙은 유지한다.
- object key는 불변으로 다룬다. 수정은 새 `assetId` + 포인터 교체 + 옛 object 삭제로 처리한다.
- 이 서비스의 모든 객체는 `api-svc/` 아래에 둔다(서비스 접두사 = 메타데이터 소유자, 상수이지 설정이 아니다). 캐릭터 미디어는 그 안의 `characters/{characterId}` 아래(캐릭터 종속 불변식).
- key는 추측 불가한 UUID를 유지한다(DB 필터링 접근 통제의 전제).

# Reconsider When

- 유출된 CDN URL로 인한 유료 콘텐츠 무단 접근이 실질 위험이 될 때 → CloudFront signed URL을 도입하고, 이때 signed 대상만 `private/` 같은 별도 prefix/behavior로 분리한다. 배포가 이제 terraform 안에 있으므로 behavior 추가는 `modules/static-cdn` 수정이고, 그때 CORS 정책의 ACAO `*`도 함께 재검토한다(공개 전제가 깨지므로).
- 캐릭터에 종속되지 않는 전역/시스템 미디어가 도입될 때(예: 앱 공용 배너).
- 스트리밍(HLS/DASH)이나 이미지 리사이즈 파생이 대량 variant를 만들어 variant 명명·폴더 규약 확장이 필요할 때.
- 멀티 리전·멀티 버킷이나 저장소 교체가 요구될 때.

# Related Code And Documents

- `app/services/storage/s3.py`, `app/api/routes/admin.py`, `app/services/chat_stream/sse.py`(`_resolve_audio_ref` — 동기 단계는 항상 `audioUrl: null` 자리), `app/services/chat_stream/opening_audio.py`(`OpeningAudioResolver` — UUID → voice-svc → `audioUrl`)
- infra 레포: `modules/asset-store`, `modules/static-cdn`, `envs/<env>/20-platform/media-cdn.tf`, `docs/decisions/v3/005-media-layer-back-in-terraform.md`
- `app/models/media`, `app/models/character/character_media.py`, `app/models/shorts`, `app/models/gallery`
- [ADR-0003 ERD v2 Restructure](ADR-0003-erd-v2-restructure.md)
- [ADR-0006 Pragmatic Layered](ADR-0006-pragmatic-layered.md)

# Open Questions

- `reactions` 카탈로그를 캐릭터별 고정 슬롯(`reactions/greeting/…`)으로 둘지, 자유 `assetId`로 둘지.
- `chat` 미디어의 소유 축을 캐릭터로 볼지, 대화방(`room`) 하위로만 둘지.
- 영상 1건이 항상 단일 파일이면 `assetId` 폴더를 생략해 flat하게 둘지(썸네일·스트리밍 variant 도입 여부에 따라 결정).
