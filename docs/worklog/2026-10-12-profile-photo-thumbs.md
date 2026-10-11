# 2026-10-12 캐릭터 대표 사진 축소본

## 무엇을 바꿨나

캐릭터 대표 사진에 카드·목록용 축소본(`thumb`, 짧은 변 512px JPEG)을 배포 때 자동으로 만들고, 탐색 카드에
`profile_photo_thumbnail_url` 을 실어 웹 첫 화면이 원본(2MB PNG) 대신 축소본을 받게 했다.
커밋: `5acf3ad` (브랜치 `feat/profile-photo-thumbs`).

- `app/services/media/thumbs.py` — 축소(`shrink_image`)와 조회(`thumb_urls`). 숏츠·게시물과 같은 `file_store.variant_type='thumb'` 변형을 쓴다. 새 체계 아님.
- `scripts/build_profile_thumbs.py` — 축소본이 없는 대표 사진만 골라 만들고 `file_store` 에 행을 넣는다. 멱등.
- `scripts/load_character_media.py` — 배포 잡 `character-media` 끝에서 위 스크립트를 부른다. `deploy/roles.yaml` 은 주석만 바뀌었다(잡 추가 없음).
- `app/services/character/explore.py`, `app/api/schemas/explore.py` — `profile_photo_thumbnail_url` 추가(축소본 없으면 원본, 사진 없으면 null).
- `profile_photo_urls`(대화·숏츠·캐릭터 목록 아바타)는 원래 축소본을 먼저 집고 있었다. 상수만 공용 모듈로 옮겼다.

## 왜

- 8~12번 캐릭터(서지안·남규리·강하린·한지우·윤서린)의 대표 사진은 배포 잡(profile-photos·character-media)으로 들어와 원본만 있었다. 1~7번은 예전에 손으로 돌린 `make_thumbnails` 로 축소본이 있었다. 그래서 목록 쿼리는 이미 축소본을 우선하는데도 새 캐릭터는 원본으로 떨어졌다.
- 웹 랜딩(`LandingPage`)은 이미 `profile_photo_thumbnail_url ?? profile_photo_url` 로 읽도록 되어 있었다(frontend main). 서버가 그 필드를 주지 않고 있었을 뿐이라 웹 수정은 필요 없다.
- `profile_photo_url` 의 의미(원본)는 바꾸지 않았다. iOS 탐색 카드·웹 스와이프 카드가 포스터로 크게 쓰고, 프로필 상세·통화 포스터도 원본을 쓴다. 필드 추가는 iOS(키 지정 디코더)·Android(org.json 수동 파싱) 모두 무시하므로 계약을 깨지 않는다.
- 새 잡을 만들지 않고 `character-media` 에 붙인 것: 대표 사진을 얹는 두 잡(profile-photos → character-media) 뒤에 돌아야 하고, 배포 계약(deploy/roles.yaml)의 잡 목록을 바꾸지 않아도 된다.
- 마이그레이션 없음(스키마 변경 없음).

## 지금 진행 중인 것

- 없음. 머지 → dev 배포 때 `character-media` 잡 로그에 `✓ media N 2xxxKB → 5xKB` 가 찍히면 끝이다.

## 다음 세션이 알아야 할 것

- 축소본은 원본과 같은 자산 폴더(`api-svc/public/characters/<id>/<asset>/thumb.jpg`)에 올라간다. 원본이 옛 구조 키면 `placement.variant_asset` 이 보호 등급 새 자산을 뽑는다(서명 URL).
- 원본 읽기는 `s3.get_bytes` 가 먼저, 실패하면 CDN 주소로 받는다(대표 사진은 공개 등급).
- 실패는 경고만 남기고 잡은 성공으로 끝난다. 축소본이 없으면 API 가 원본으로 폴백하므로 느릴 뿐 깨지지 않는다. 다음 배포가 다시 시도한다.
- 대표 사진을 바꾸면 새 미디어가 생기므로 다음 배포에서 축소본도 새로 생긴다. 옛 미디어의 축소본은 남는다(지우지 않음).
- 되돌리기: 이 커밋을 revert 하면 응답에서 `profile_photo_thumbnail_url` 이 빠지고 웹은 원본으로 폴백한다. 이미 만든 `thumb` 행은 그대로 두어도 무해하다(목록 아바타가 계속 축소본을 쓴다). 지우려면 `DELETE FROM file_store WHERE variant_type='thumb' AND media_id IN (대표 사진 미디어)` — 운영 DB 변경이니 백업 먼저.
- `tests/migrations/test_yoon_seorin_registration.py` 는 대표 사진 행을 `file_store` 변형 구분 없이 세는 단언이 있다. CI 에는 버킷 설정이 없어 축소본 단계가 건너뛰어지므로 통과하지만, 버킷이 잡힌 환경에서 돌리면 행이 하나 더 나온다.
- 프로필 상세(`GET /characters/{id}`)에는 축소본 필드를 넣지 않았다. 웹 채팅방 헤더 아바타가 상세의 원본을 쓴다 — 필요하면 같은 방식으로 추가한다.
