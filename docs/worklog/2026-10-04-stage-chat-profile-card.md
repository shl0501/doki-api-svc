# 2026-10-04 만남 전 이야기(카톡 화면)·프로필 카드·윤채린 등록

## 무엇을 바꿨나

- 다른 세션이 `api-svc-story-romance`·`frontend-story-romance` 에 커밋하지 않고 두었던
  만남 전 이야기(선택·연락·도착) 구현을 main 위로 옮겼다. 리비전은 103 → **106**.
- 107 패널 `locale`, 108 `character_profile_card`, 109 윤채린 등록(내린 채).
- `GET /characters/{id}` 에 `locale` 쿼리, 프로필 카드 항목, `tmi_items`, `content_locale`.
- 배포 잡 `scripts.load_stage_intro_panels` 가 두 묶음 파일을 적재한다.
- 프론트(같은 이름의 브랜치): 세 클라이언트의 이야기 렌더러, 프로필 카드 뒷면.

커밋 해시는 PR 본문에 있다(브랜치 `feat/chaerin-stage-chat-profile`).

## 왜

- 사용자 지시: 윤채린 등록, 기존 5명 + 윤채린 카톡 화면 적용, TMI 등 신상 적용,
  프로필 카드. 이어서 "DB·백엔드만 고치면 바뀌게, 영어·일본어도 가능하게".
- 운영 DB 에 직접 접근할 수 없다. 그래서 내용은 묶음 파일 → 배포 잡으로 넣는다.
- 윤채린은 사진·영상·음성·chat-svc 챕터가 없다. 켜면 빈 프로필과 깨지는 통화가
  나가므로 `is_active`·`call_enabled`·`chat_enabled` 를 전부 끈 채로 등록했다.
- UID 를 DB 가 무작위로 만들면 환경마다 값이 달라 chat-svc 콘텐츠가 한 환경에서만
  맞는다. 이름에서 만든 UUID(v5)를 109에 적었다(유이·정다은과 같은 방식).

## 지금 진행 중인 것

- 윤채린 사진(단계당 3장)·프로필 사진·영상 세트·음성·chat-svc 챕터가 없다.
  사진이 나오면 묶음에서 `photos_pending` 을 지우고 PHOTO 패널 3칸을 넣는다.
- 영어·일본어 번역문이 없다. 구조만 있다(없는 언어는 한국어로 내려간다).
- `api-svc-story-romance`·`frontend-story-romance` 작업 트리는 그대로 두었다.
  내용은 이 브랜치로 옮겨졌으니 그쪽에서 103을 다시 올리면 번호가 겹친다.

## 다음 세션이 알아야 할 것

- **배포 잡이 매번 덮어쓴다.** DB 에서 패널·프로필 카드를 직접 고치면 다음 배포에서
  묶음 내용으로 돌아간다. 고칠 곳은 `data/approved_stage_stories.json`,
  `data/character_profile_cards.json` 이다.
- **되돌리기**: 묶음 파일을 이전 커밋으로 돌려 배포한다. 예전 웹툰 패널 내용은
  `scripts/load_stage_intro_panels.py` 의 git 이력(`PANELS`)에 있다. 스키마까지
  되돌리려면 새 타입 행과 번역 행을 먼저 지워야 106·107 downgrade 가 통과한다.
- **구버전 앱**은 MESSAGE·CHOICE·ARRIVAL 을 모른다. 건너뛰고 독백과 사진만 그린다.
  선택지와 도착 버튼은 새 앱에서만 보인다.
- 109는 **빈 DB 에서 아무것도 하지 않는다.** 시드가 id 를 직접 넣기 때문이다. 새
  환경에 윤채린을 넣으려면 시드 묶음을 다시 뽑는다.
- 윤채린을 켤 때는 chat-svc 챕터의 UID 를 109에 적힌 값으로 적는다.
- 내린 캐릭터도 `GET /characters/{id}` 로는 열린다(기존 동작). 윤채린의 프로필 카드는
  그 주소로 볼 수 있지만, 통화할 단계가 없어 만남 전 이야기는 응답에 없다.
