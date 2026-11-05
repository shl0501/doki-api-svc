# 남자 3명·애니 2명 등록 (프로필만)

## 무엇을 바꿨나
`data/characters/` 에 서도하·백이준·권태윤(남자)·윤채이·차유건(애니, 이름은 가칭) 정의 파일 5개를 더했다.
`scripts.load_characters` 가 정의 파일의 `categories` 를 홈 칩에 넣는다. 대표 사진 5장을
`data/profile_photo_uploads/` 와 `scripts/set_profile_photos.PROFILE_PHOTOS` 에 더했다. 커밋 해시는 PR 참고.

## 왜
스토어 스크린샷에 남자·애니 캐릭터가 들어가는데 실서버에는 없었다. 사용자 지시: "프로필이라도 뜨게".

## 지금 진행 중인 것
- 다섯 명 모두 꺼진 채(`is_active`·`call_enabled`·`chat_enabled` = false)로 등록된다. 통화·채팅 콘텐츠(단계 이야기·영상)는 없다.
- 안드로이드는 `android.all_characters_enabled` 가 켜져 있어 꺼진 캐릭터도 목록·프로필에 나온다 — 배포 직후 실사용자에게 보인다.
- 앱은 성별과 상관없이 "여자친구 만들기" 문구를 쓴다. 남자 캐릭터 문구는 앱 수정이 따로 필요하다.

## 다음 세션이 알아야 할 것
- 이름을 바꾸려면 정의 파일이 아니라 DB(`character.name`)를 고친다. handle·uid 는 바꾸지 않는다 — uid 가 handle 에서 나온다.
- 대표 사진 표는 이름으로 캐릭터를 찾는다. 이름을 DB 에서 바꾸면 `PROFILE_PHOTOS` 의 키도 같이 바꿔야 한다.
- 되돌리기: 목록에서 감추려면 `character.hidden_ids` 에 id 를 넣는다(행 삭제는 하지 않는다).
