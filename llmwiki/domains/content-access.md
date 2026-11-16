---
schema_version: "llmwiki-1.0"
id: "DOMAIN-CONTENT-ACCESS-001"
type: "domain"
title: "Content Access Domain"
description: "Binary ALL or ADULT character audience ratings and verified-member enforcement across discovery, delivery, conversation, and purchase"
status: "draft"
owners:
  - "TBD"
tags:
  - "content-access"
  - "identity"
  - "authorization"
applies_to:
  - "app/services/content_access.py"
  - "app/models/character/character.py"
  - "app/api/routes/characters.py"
  - "app/api/routes/shorts.py"
  - "app/api/routes/gallery.py"
  - "app/api/routes/conversations.py"
  - "app/api/routes/products.py"
  - "app/services/credit/special_clip.py"
  - "app/services/viewer_region.py"
  - "app/services/member/adult_self_declaration.py"
  - "app/services/viewer.py"
source_refs:
  - kind: "raw"
    path: "llmwiki/raw/2026-11-16-legacy-ui-content-access.md"
  - kind: "raw"
    path: "llmwiki/raw/2026-09-21-binary-content-audience.md"
  - kind: "raw"
    path: "llmwiki/raw/2026-09-25-special-clip-purchase-access.md"
  - kind: "raw"
    path: "llmwiki/raw/2026-10-21-android-adult-content.md"
  - kind: "raw"
    path: "llmwiki/raw/2026-10-29-morning-call-device-platform.md"
related_docs:
  - "auth-domain.md"
  - "credit-commerce.md"
  - "../decisions/ADR-0021-portone-payment-integration.md"
verification: "corroborated"
created_at: "2026-09-21"
updated_at: "2026-11-16"
review_after: "2027-03-21"
---
# Content Access Domain

## Sources Of Truth

- 회원의 검증된 생년월일: `member_identity.birth_date`.
- 콘텐츠 이용 등급: `character.audience_rating`의 `ALL` 또는 `ADULT`.
- 유료 콘텐츠 소유 권한: `member_shorts_entitlement`.
- 유료 특별행동 소유 권한: `member_special_clip_entitlement`.
- 캐릭터 설정 나이: `character.age`이며 표시·페르소나 전용이다. 접근 판정 근거가 아니다.

## Rating Inheritance

캐릭터가 등급의 정본이고 프로필·쇼츠·갤러리·사진·클립·채팅·통화·연결 상품이 같은
등급을 상속한다. 운영자는 캐릭터 한 곳만 분류한다. 기존 공개 콘텐츠는 migration 084에서
`ALL`로 보존하며, 백오피스가 `ADULT`로 바꾸는 순간 모든 진입점에 같은 정책이 적용된다.

## Viewer Policy

`android.content_identity_verification_required`가 false이면 성인 콘텐츠 스위치가 켜진 안드로이드의
미인증 회원과 비로그인 방문자도 콘텐츠를 열 수 있다. 실제 인증 결과(`verified`, `is_adult`)를
바꾸거나 인증 기록을 만들지 않는다. 콘텐츠 등급·유료 구매·관계 단계·지역 제한과 이미 본인인증으로
확인된 미성년 제한은 유지한다. iOS의 플랫폼별 숨김은 별도 정책이다.

2026-11-16 사용자가 적용 범위를 안드로이드로 한정했다. migration 196이 이 설정을 false로 넣고,
195가 바꾼 웹·iOS 공통 설정을 백업에서 복구한다. 안드로이드 본인인증 진입점만 끈다.
`android.content_cohorts_enabled=false`는 안드로이드 요청에서만 신규·기존 콘텐츠 분기를 무시한다.
웹·iOS의 `content.segments`와 관리자 미리보기·파일럿 제한은 보존한다.
값이 true이거나 누락·오류이면 아래 기존 인증 요구를 적용한다.

아래 표는 인증 요구가 켜진 웹(그리고 스위치가 켜진 안드로이드)의 소비 판정이다. 앱 목록 제외는 Android Switch 절을 본다.

| 회원 상태 | `ALL` | `ADULT` |
|---|---|---|
| 익명 | 허용 | 목록 제외, 직접 접근 거절 |
| 로그인·미인증 | 허용 | 목록 제외, `IDENTITY_VERIFICATION_REQUIRED` |
| 인증된 미성년 | 허용 | 목록 제외, `ADULT_REQUIRED` |
| 인증된 성인 | 허용 | 허용 |

성인 판정은 `services.identity.is_adult`의 연 나이 규칙을 재사용한다. 생년월일이 없거나 인증
시각이 없으면 fail closed로 처리한다.

## Overseas Viewers (2026-10-07)

위 표는 **국내(KR) 접속**이다. 접속 지역은 CloudFront `CloudFront-Viewer-Country`·
`CloudFront-Viewer-Country-Region` 헤더로 판별한다(`services.viewer_region`). 헤더 위조는 ALB가 막는다 —
api 규칙이 CloudFront만 아는 비밀 헤더 `X-Origin-Verify`를 요구하므로(infra, dev·prod 모두) 앱에 닿는 요청은
전부 CloudFront를 거친 것이고 국가 헤더를 그대로 믿는다. 헤더가 없거나 모양이 틀리면 KR(국내 본인인증 규칙)로 본다.
해외(KR 아님) 접속은 다음 순서로 판정한다(사용자 결정 — 인도·일본 포함, 법률 검토 권고).

1. `adult.blocked_countries`(나라) 또는 미국이면 `adult.blocked_us_regions`(주)에 걸리면 누구도 못 본다
   (`REGION_RESTRICTED`). 본인인증 성인도 막는다. 미국인데 주를 모르면 막는다.
2. 본인인증으로 미성년이 확인된 회원은 `ADULT_REQUIRED`. 자기 신고로 풀지 않는다.
3. 본인인증 성인은 연다.
4. `adult.overseas_self_declare_enabled`가 true이고 회원이 `POST /api/v1/members/me/adult-self-declaration`
   으로 "18세 이상" 자기 신고(`member.adult_self_declared_at`)를 했으면 연다. 아니면
   `ADULT_SELF_DECLARATION_REQUIRED`(스위치가 false면 `IDENTITY_VERIFICATION_REQUIRED`).

위 세 설정 행이 없거나 값이 틀리면 그 행에 기대는 판정만 닫고 오류 로그를 남긴다(500 으로 새지 않는다).
`adult.blocked_countries`를 모르면 해외 전체를, `adult.blocked_us_regions`를 모르면 미국 전체를
`REGION_RESTRICTED`로 막는다. `adult.overseas_self_declare_enabled`를 모르면 false로 본다. 국내는 이 행들을 읽지 않는다.

자기 신고는 프로필 생년월일상 만 18세 이상인 회원만 할 수 있다. 생년월일이 없는 게스트와 만 16~17세 회원은 신고할 수 없고, 익명은 어디서든 못 본다.
신고는 국내 접속에서 409로 거절한다. 같은 회원이 국내에서 접속하면 다시 본인인증이 필요하다.
클라이언트용 요약은 `GET /api/v1/identity/me`의 `adult_gate`(`identity`·`self_declare`·`blocked`·null)
와 특별행동 `lock_reason`(`self_declaration_required`·`region_restricted`)이다.

## Android Switch (2026-10-21)

`android.adult_content_enabled`(공개, 처음 값 false)가 켜지면 안드로이드(`X-Client-Platform: android`)는
성인 축에서 **웹과 같다**(`content_access.adult_platform`). 꺼져 있거나 iOS·헤더 없음이면 아래 앱 규칙 그대로다.

- 목록·탐색·검색·쇼츠·게시글은 성인 등급 항목을 싣는다(`viewer_lists_adult_items`). 동기 `viewer_lists_adult` 는
  DB 를 못 여는 iOS 숨김 판정(`hidden_from_client`)에만 남는다.
- 본인인증 성인이 아니면 캐릭터 카드는 `locked: true` 와 `lock_reason` 을 싣는다. 안드로이드의 잠긴 탐색 카드는
  탐색 영상·화질 변형·원본 사진을 빼고 얼굴 축소본만 준다. 웹 카드는 오늘처럼 받는다(`locked` 만 더해진다).
- 쇼츠·게시글의 성인 편은 `lock_reason` 을 싣고 원본 주소 없이 흐린 사본만 준다(웹과 같은 규칙).
- 프로필·갤러리·통화·채팅·스트림은 웹과 같은 `IDENTITY_VERIFICATION_REQUIRED`·`ADULT_REQUIRED` 403 이다.
- 특별행동의 성인 영상도 같은 축을 따른다 — 인증 성인 안드로이드에 열린다.

판정 함수(`adult_platform`·`require_audience_access`·`require_character_access`)는 받는 쪽(`app.services.viewer.Viewer`:
플랫폼·접속 국가)을 `viewer` 인자로 받는다. 주지 않으면 지금 요청의 값이다. 요청 밖(모닝콜 워커)에서는 요청 문맥이
없어 기본값(플랫폼 모름·KR)이 되므로, 워커는 기기 행으로 받는 쪽을 만들어 넘긴다(`device_viewer`, morning-call 도메인).

앱은 같은 키를 읽어 잠긴 항목에 자물쇠를 그리고, 누르면 앱 안 본인인증(`android.identity_verification`)으로 보낸다.
옛 안드로이드 빌드는 `locked` 를 모르므로, 이 스위치는 잠금을 그리는 빌드가 퍼진 뒤에 켠다.

## Enforcement Boundary

- `GET /api/v1/identity/me`는 익명에게도 개인정보 없이 현재 요청의 `adult_gate`를 준다.
  웹은 게스트·로그아웃 상태에서도 이 값을 조회하므로 인증 요구 해제 후 모자이크를 남기지 않는다.
  조회 실패·이전 계정의 늦은 응답으로 잠금을 풀지 않는다.
- 목록·검색·탐색·쇼츠·팔로잉·좋아요·대화 목록은 허용되지 않은 `ADULT` 캐릭터를 쿼리에서 제외한다.
- 프로필·갤러리·미디어·좋아요·채팅·스트림·통화는 직접 ID 또는 handle 호출도 403으로 거절한다.
- 상품에 연결된 쇼츠 중 하나라도 `ADULT` 캐릭터 것이면 구매 전에 같은 성인 검사를 한다.
- 특별행동 목록은 영상별 `audience_rating`도 검사한다. 잠긴 행은 목록에 남기되 원본 URL은
  `null`이고 `lock_reason`이 본인인증·성인·구매 중 무엇이 필요한지 설명한다.
- 특별행동 구매는 영상별 성인 검사를 크레딧 차감보다 먼저 수행한다.
- 연령 자격과 구매 권한은 별개다. 성인이어도 유료 권한이 없으면 원본 URL을 받지 못하고,
  구매 권한이 있어도 성인 자격이 없으면 접근하지 못한다.

## Item Rating On Web Lists

웹은 인증 전에도 항목 단위 `ADULT` 쇼츠·게시글을 목록에 넣어 준다(흐림과 성인인증 안내를 그리기
위해서다). 그래서 목록 응답은 다음 둘을 지킨다.

- `audience_rating` 은 **항목 등급과 캐릭터 등급 중 센 쪽**이다. 2026-10-04 이전에는 게시글이
  등급을 아예 싣지 않았고 쇼츠가 캐릭터 등급만 실어서, 전체 이용가 캐릭터의 성인용 편이 웹에서
  흐려지지 않았다.
- `ADULT` 항목은 인증된 성인이 아니면 원본 주소를 주지 않는다(쇼츠 `video_url`·`variants`, 게시글
  `media_urls`). 축소본은 준다 — 웹이 그 위에 흐림을 얹는다.

## Shorts And Gallery Are The Same Content

2026-10-04 운영 규칙: 숏츠에 뜨는 것과 갤러리(게시글)에 뜨는 것은 같은 콘텐츠다. 같은 미디어를
양쪽에 함께 올리고, 등급과 설명도 같다(`scripts/load_content_media.py` 가 강제한다).

유료는 숏츠 쪽에만 적는다(`shorts.access_tier`, `product`, `member_shorts_entitlement`). 게시글은 같은
미디어의 숏츠가 유료이면 프로필의 "너에게만" 탭 글이 된다(`GalleryItem.visibility = "girlfriend"`).
이 글은 두 조건을 모두 채워야 열린다.

- 여자친구 단계(`cleared_stage_count >= 3`) — 탭이 열린다. 그 전에는 원본도 선명한 축소본도 주지 않고
  흐린 사본(`thumb_blur`)만 준다 — 무엇이 기다리는지는 보이게. 같은 미디어의 숏츠도 흐린 사본은 누구에게나 준다.
- 숏츠 상품 구매 — 그 글이 열린다. 숏츠에서 산 것이 게시글에서도 열린다.

`gallery.access_tier` 는 옛 표시용 값으로 남아 있고 잠금에는 쓰지 않는다. 2026-10-04 기준 유료
숏츠는 없고, 숏츠 상품을 살 수 있는 클라이언트 화면도 없다(특별행동 구매만 있다).

## Known Limitation

원본 미디어는 서명 주소로만 내려준다([ADR-0032](../decisions/ADR-0032-signed-media-urls-and-access-class-keys.md)).
API는 허용되지 않은 회원에게 주소를 주지 않고, 준 주소는 만료 시각(기본 12~24시간)이 지나면 죽는다.
만료 전에 공유된 주소는 회수하지 못한다.

2026-10-08 기준 CDN 은 아직 서명을 강제하지 않는다(ADR-0032 Rollout Status). 강제 전까지는 옛 구조의
주소가 서명 없이도 열린다 — 흐린 사본과 원본이 같은 폴더에 있는 항목은 주소를 바꿔 원본을 볼 수 있다.

`character_clip.audience_rating`과 레거시 `character_action.audience_rating`은 특별행동 영상별
접근 판정의 정본이다. `ADULT`이면 본인인증을 마친 성인만 URL과 구매 경로를 사용할 수 있다.
`/call-clips`는 보호 영상(유료·성인·private 탭)을 자동 재생 후보에서 제외하고, `/special-clips`만 잠금 메타데이터를
노출한다. 캐릭터 자체가 `ADULT`이면 더 바깥의 캐릭터 등급 검사도 그대로 적용된다.
