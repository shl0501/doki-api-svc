---
schema_version: "llmwiki-1.0"
id: "ADR-0032"
type: "decision"
title: "Signed Media URLs and Access-Class Key Layout"
description: "Originals are served only through CloudFront signed URLs issued by api-svc with window-aligned expiry; object keys move to api-svc/{public|protected}/characters/{id}/{assetId} with random asset ids and no usage segment, and responses stop exposing storage-derived identifiers"
status: "draft"
owners:
  - "TBD"
tags:
  - "decision"
  - "media"
  - "storage"
  - "security"
applies_to:
  - "app/services/storage"
  - "app/services/media/blur.py"
  - "app/services/character/photo_plan.py"
  - "app/services/conversation/service.py"
  - "app/api/routes/characters.py"
  - "deploy/roles.yaml"
source_refs:
  - kind: "human"
    ref: "2026-10-08 제보(블러 썸네일 주소를 바꾸면 원본이 열림)와 그에 따른 설계 대화 — 서명 주소, public/protected 구조, 스테이지 자산은 protected"
related_docs:
  - "ADR-0007-s3-media-key-structure.md"
  - "../domains/content-access.md"
  - "../contracts/CONTRACT-0001-conversation-send-message.md"
verification: "corroborated"
created_at: "2026-10-08"
updated_at: "2026-10-08"
review_after: "2027-04-08"
---
# Context

[ADR-0007](ADR-0007-s3-media-key-structure.md)은 CDN 배포를 공개로 두고 "주소를 아는 사람 = 공개"를 받아들였다. 보호는 추측할 수 없는 key 하나였다. 2026-10-08 제보로 그 전제가 여러 곳에서 깨져 있음이 확인됐다(dev CDN 실측).

- 잠긴 항목의 흐린 사본 `…/shorts/<id>/thumb_blur.jpg` 가 원본 축소본과 같은 폴더에 있어 파일 이름만 바꾸면 원본이 열렸다. 영상 본체는 같은 id 의 `gallery/` 폴더에 있어 그것도 열렸다.
- 잠긴 특별행동·클립 응답의 `asset_id` 가 저장 폴더 이름이었고, 일부 폴더는 읽히는 이름이었다(`calls/{clip_key}__{세대}`, `chat/{photo_key}`).
- 웹에는 잠긴 채팅 사진의 원본 주소를 내려주고 화면에서만 흐렸다(CONTRACT-0001 의 옛 contradiction).
- 새 콘텐츠의 폴더 이름은 무작위 UUID 가 아니라 원본의 내용 해시였다(ADR-0007 의 Must Preserve 와 어긋남).
- 정상 구매자가 공유한 주소는 영구히 열려 있었다.

# Problem

새는 길을 하나씩 막으면 새 응답 필드·새 적재 도구가 생길 때마다 같은 종류가 다시 생긴다. "주소를 모른다"가 아닌 다른 것으로 원본을 지켜야 한다.

# Decision Constraints

- 스토어에 나간 iOS·Android 앱이 dev 도메인을 본다. 전환의 모든 단계에서 설치된 앱이 동작해야 한다.
- 클라이언트 캐시 일부는 전체 URL 을 키로 쓴다(Android Coil·Media3, iOS 쇼츠 캐시, 브라우저 HTTP 캐시). 요청마다 주소가 달라지면 전부 빗나간다.
- api-svc 태스크는 여러 개다. 같은 객체에 태스크마다 다른 주소가 나오면 같은 문제가 생긴다.
- CDN·버킷 정책은 경로 앞부분으로만 규칙을 걸 수 있다.

# Decision

1. **원본은 서명 주소로만 열린다.** 주소를 만드는 문은 `storage.media_url(key)` 하나다. `api-svc/public/` 아래는 그대로, 그 밖은 전부 CloudFront 서명(canned policy)을 붙인다. 기본이 서명이라 새 종류의 자산이 공개로 새지 않는다. CDN 쪽 강제는 infra `v3/009` 가 한다.
2. **`media_url` 은 볼 수 있다고 판단한 항목에만 부른다.** 잠긴 항목에 부르면 그 순간 열쇠를 건네는 것이다. 잠긴 항목에는 흐린 사본만 준다.
3. **만료 시각을 구간에 맞춘다.** `off = crc32(key) % W; expires = ((now + off) // W + 2) * W - off`. `W` 는 `MEDIA_SIGNING_WINDOW_SECONDS`(기본 12시간) — 유효 시간은 `W`~`2W`, 같은 객체의 주소는 `W` 동안 같다. 구간 경계는 키마다 달라 주소가 한꺼번에 바뀌지 않는다.
4. **서명 키는 RSA 다.** PKCS#1 v1.5 서명이 결정적이라 태스크가 달라도 같은 주소가 나온다. 다른 종류의 키는 거절한다.
5. **운영에서는 서명 키 없이 뜨지 않는다.** 버킷이 설정된 운영 환경에서 `MEDIA_SIGNING_KEY_ID`·`MEDIA_SIGNING_PRIVATE_KEY` 가 비면 부팅이 실패한다. 로컬·테스트는 서명 없이 내려준다.
   두 값은 provisioning 레포의 `provision-signing-key` 가 짝으로 만든다(2026-10-14 부터). 키 ID 를 infra 사실 표로, 비밀 키를 GitHub Environment secret 으로 따로 받던 때는 키를 바꿀 때 두 곳을 같은 배포 전에 맞춰야 했다 — 어긋나면 보호 주소가 전부 403 이다. 지금은 공개 키 등록(infra apply)을 확인한 뒤 두 값을 한 번에 쓴다.
6. **key 구조는 접근 등급을 맨 앞에 둔다.**

   ```
   api-svc/public/characters/{characterId}/{assetId}/{variant}.{ext}      프로필 사진, 스토리 카드, 흐린 사본
   api-svc/protected/characters/{characterId}/{assetId}/{variant}.{ext}   그 외 전부
   ```

   - 등급은 파일의 성격으로 정하고 지금 유·무료인지로 정하지 않는다. 무료 항목은 모두에게 서명해 주면 된다 — 유료로 바꿔도 객체는 움직이지 않는다. 애매하면 `protected`.
   - 한 폴더에는 한 등급만 둔다. 흐린 사본은 원본과 무관한 자기 `assetId` 로 `public/` 에 두고, 둘의 연결은 `file_store` 에만 있다.
   - `assetId` 는 무작위 값이다. 내용 해시도, `clip_key`·`photo_key` 같은 이름도 아니다. 그 이름들은 DB 컬럼에 있다.
   - 용도(`shorts`·`gallery`·`calls` …)는 경로에 없다. 자산 하나는 폴더 하나다.
   - 스테이지 사진·영상은 `protected` 다. API 는 지금처럼 모든 스테이지의 주소를 서명해 내려준다.
7. **응답은 저장 위치에서 온 값을 싣지 않는다.** `CharacterActionItem.asset_id` 는 항상 null 이고, 레거시 특별행동의 `clip_key` 는 `legacy__{action.id}` 다. `clip_key`·`photo_key` 는 DB 컬럼 값이라 그대로 싣는다.
8. **만남 전 이야기의 사진도 미디어다.** 행은 `image_media_id` 로 미디어를 가리키고 주소는 그 파일 키로 만든다. 행의 `image_url` 은 묶음 파일·시드가 그림을 가리키는 원천 이름이고 내려주지 않는다. 미디어에 이어지지 않은 사진은 주소가 없다(옛 주소로 떨어지지 않는다) — 배포 잡이 원본을 못 찾으면 배포가 멈춘다.
9. **잠긴 채팅 사진의 원본 주소는 어느 클라이언트에도 주지 않는다.** `photo.url` 은 null, 흐린 사본이 `photo.preview_url` 로 간다.

## Rollout Status

| 항목 | 상태(2026-10-12) |
|---|---|
| 1~5 서명, 7·9 응답 변경 | dev 배포(2026-10-09). prod 미배포 |
| CDN 키 그룹·등급별 동작 | dev apply(2026-10-09). prod 는 키 쌍부터 |
| 6 key 구조 — 새 쓰기 | dev 배포. `app/services/storage/keys.py` 가 키를 만들고 `put_bytes` 가 규약 밖 키를 거절한다. 적재 잡(쇼츠·게시물, 통화 클립, 캐릭터 미디어, 프로필 사진, 축소본)과 흐린 사본이 새 구조로 쓴다 |
| 6 key 구조 — 기존 객체 이전 | dev 완료(2026-10-10, 미디어 1,749·파일 2,213, 실패 0). 옛 객체는 지우지 않았다. 시드 번들을 2026-10-12 에 dev 에서 다시 뽑아 새 환경은 처음부터 새 구조로 시작한다 — 그래서 이전 잡(`scripts/relocate_media.py`)은 배포 잡 목록에서 뺐다. 스크립트는 남아 있고 손으로 돌릴 수 있다(멱등) |
| 6 key 구조 — 만남 전 이야기 사진 | dev 배포. 행이 미디어를 가리키고(`image_media_id`, 132) 주소는 그 파일 키로 만든다. 배포 잡이 그림을 공개 자산으로 올려 잇는다(`scripts/story_card_images.py`). 원본 69장은 2026-10-08 에 옛 버킷에서 dev 버킷의 옛 자리로 복사해 뒀다 |
| 6 key 구조 — 아직 옛 자리 | 립싱크 세트의 신규 등록(`register_lipsync` 는 있는 자리를 그대로 등록한다 — 등록한 뒤 `python -m scripts.relocate_media` 를 손으로 돌려 옮긴다), TTS 캐시(`api-svc/tts/` — 공개 밖이라 서명 대상이고 옮기지 않는다), backoffice 업로드 |
| CDN 서명 강제 | dev 적용(2026-10-10) — 옛 구조 경로를 포함해 공개 접두사 밖은 전부 서명을 요구한다. prod 는 처음부터 켠다(무서명 주소를 들고 있는 클라이언트가 없다) |

dev 의 `file_store.key` 와 시드 번들은 전부 새 구조다. ADR-0007 을 `superseded` 로 바꾸는 일이 남았다.

## Source Identity

키가 무작위가 되면서 적재 도구는 키로 "이미 올렸나"를 판별할 수 없다. 판별 값은 `file_store.source_ref` 다.

- 적재 도구는 예전에 키로 쓰던 문자열을 그대로 `source_ref` 로 쓴다. 131 마이그레이션이 기존 행에 `source_ref = key` 를 채웠고 이전 잡은 `key` 만 바꾸므로, 이미 올라간 원천은 다시 올라가지 않는다.
- 공개 종류(프로필 사진)로 올리는 사본은 `<원천>#profile_photo` 다(`placement.scoped_ref`). 같은 원본이 단계 사진(protected)으로도 쓰일 수 있고 미디어 하나는 등급 하나라, 둘이 같은 값으로 서로를 찾으면 안 된다.
- 시드 번들은 이 컬럼을 싣는다(2026-10-12 에 다시 뽑은 번들부터). 새 환경에서도 적재 잡이 시드로 들어온 원천을 알아보고 다시 올리지 않는다 — 빈 DB·빈 버킷에 번들을 넣고 적재 잡을 전부 돌려 올라가는 객체가 0개인 것을 확인했다. 그러므로 새 환경의 버킷에는 `api-svc/public/`·`api-svc/protected/` 객체가 먼저 복사돼 있어야 한다.
- 업로드와 행 삽입 사이에 죽으면 객체 하나가 고아로 남고 다음 실행이 새 키로 다시 올린다. 받아들인다.

# Decision Rationale

- 서명은 접근 통제를 "주소를 모른다"에서 "서버가 허락했다"로 옮긴다. 주소가 새거나 유도돼도 열리지 않으므로 Context 의 길 대부분이 한 번에 닫힌다.
- 구간 정렬은 만료가 있는 주소와 전체 URL 캐시를 함께 살린다.
- 등급을 경로 맨 앞에 두면 CDN 규칙이 한 줄이 되고 infra 가 분류를 알 필요가 없다.

# Alternatives Considered

- 주소만 추측 불가능하게(흐린 사본 이동, 응답에서 폴더 이름 제거, 노출된 원본 재키잉).
- 잠길 수 있는 분류에만 서명.
- 서명 쿠키.
- API 가 바이트를 중계(CONTRACT-0003 의 음성 프록시 방식).

# Why Alternatives Are Not Selected Now

- 주소만 숨기는 안은 드러난 길만 막고 주소 공유를 못 막는다.
- 분류별 서명은 새 분류의 기본이 공개가 되고 분류 이름이 CDN 규칙에 박힌다.
- 미디어가 웹 문서와 다른 오리진이고 앱 세 종이 쿠키를 다루지 않는다.
- 통화 클립만 9.7GB 다. 중계는 엣지 캐시를 버린다.

# Evidence

- 2026-10-08 dev CDN: `…/shorts/6965…/thumb.jpg` 200, `…/gallery/6965…/original.mp4` 200(서명 없음).
- RSA-2048 서명 0.63ms/건(로컬 측정). 서명 결과는 프로세스 LRU 로 구간 동안 재사용한다.
- `tests/services/test_media_signing.py` — 공개 키로 서명 검증, 구간 안 동일 주소, 운영 부팅 가드.

# Accepted Downsides And Technical Debt

- 전체 URL 을 캐시 키로 쓰는 클라이언트는 구간이 바뀔 때마다 한 번 다시 받는다. 부담이 크면 `MEDIA_SIGNING_WINDOW_SECONDS` 를 늘린다(공유된 주소가 그만큼 오래 산다).
- 서명 주소를 받은 사람은 만료까지 그 주소를 남에게 줄 수 있다.
- 화면을 최대 유효 시간보다 오래 열어 두면 그 뒤에 받는 미디어가 403 이다. 목록을 다시 받으면 새 주소가 온다.
- 이전 잡은 옛 객체를 지우지 않는다. CDN 이 서명을 강제하기 전까지 옛 주소는 서명 없이 열린다.
- 립싱크 세트는 매니페스트 주소만 서명된다. 세그먼트를 받으려면 폴더 단위 정책이 필요하다 — 지금 이 주소를 쓰는 클라이언트는 없다.
- 레거시 CDN(`d2vnjr9ky4ygi1.cloudfront.net`)은 이 결정과 무관하게 seed 시절 원본을 옛 경로로 내준다. 만남 전 이야기 사진이 이 서비스의 CDN 으로 옮겨진 뒤 그 배포의 요청량을 보고 닫는다 — 별도 운영 조치다.
- 만남 전 이야기 행의 `image_url` 은 원천 이름으로 남는다. 이름 모양이 옛 CDN 의 절대 URL 이다(`docs/tech-debt.md` S2).

# Must Preserve

- 클라이언트에 나가는 미디어 주소는 `storage.media_url` 로만 만든다.
- 잠긴 항목에 `media_url` 을 부르지 않는다.
- `api-svc/public/` 에는 누구에게나 언제든 보여도 되는 파일만 둔다.
- 서명 주소를 담는 서버 쪽 캐시의 수명은 서명의 최소 유효 시간보다 짧아야 한다(`CALL_CLIPS_CACHE_SECONDS` < 구간, 부팅에서 확인).

# Reconsider When

- 주소 공유가 실제 피해로 확인될 때 → 구간을 줄이거나 회원별 정책(custom policy)으로 간다.
- 스트리밍(HLS)처럼 한 자산이 여러 파일로 나뉠 때 → 폴더 단위 정책(custom policy)이 필요하다. 립싱크 매니페스트가 같은 경우다.

# Related Code And Documents

- `app/services/storage/s3.py`, `app/services/storage/signing.py`, `app/services/storage/keys.py`, `app/services/storage/placement.py`
- `scripts/relocate_media.py`, `alembic/versions/131_media_access_class_keys.py`
- `scripts/story_card_images.py`, `alembic/versions/132_story_image_media.py`
- `app/config.py` (`media_signing_*`)
- infra `terraform/docs/decisions/v3/009-media-signed-urls-access-class-prefix.md`
- provisioning `src/provisioning/provision_signing_key.py`, `signing/media.yaml`
