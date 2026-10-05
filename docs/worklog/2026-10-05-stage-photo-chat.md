# 2026-10-05 만남 전 이야기 · 사진 채팅(photo_chat) 화면

## 무엇을 바꿨나

- WEB·iOS·Android 에 새 화면 `photo_chat` 을 더했다. 표지 → 검은 화면 가운데 독백 → 분홍 빛 알림(눌러야 열림)
  → 흰 채팅방(답장 시트) → 그녀가 보낸 사진이 로딩 후 화면 가득 펼쳐짐 → 사진 위 자막 → 첫마디 → 받기.
  프론트 짝: frontend `feat/stage-photo-chat`(0fe051d).
- 서버 짝: api-server `feat/stage-photo-chat`(d2c87b9). presentation 에 `layout`·`ending_line`·`timing` 을 더하고
  서연 2·하은 2·세라 2 대본을 새 순서로 바꿔 photo_chat 을 켰다.
- 명세 `docs/specs/2026-10-05-stage-photo-chat.md`, 승인 시안 `docs/prototypes/stage-photo-chat-2026-10-05.html`.

## 왜

- 사용자와 시안을 여러 번 다듬은 결과다. 사진이 이야기와 따로 놀지 않게 "받은 사진 → 다가가는 장면 → 돌아보는 얼굴"
  순서로 놓고, 채팅에서 장면으로 넘어갈 때 "그녀가 사진을 보냈다"는 이유를 만들었다.
- 화면을 켤지(layout), 마지막 대사(ending_line), 연출 속도(timing 11개)까지 서버가 정한다. 문구·사진·순서·속도를
  바꿀 때 앱 재심사가 필요 없다. layout 이 없는 스테이지는 이전 화면 그대로다.

## 지금 진행 중인 것

- 배포 전이다. 세 앱 모두 스토어 빌드가 나가야 새 화면이 보인다.
- `ending_line` 은 개발 샘플에 있던 통화 첫 대사를 옮겨 적었다. 실제 통화에서 chat-svc 가 여는 첫 대사와 같은지
  맞춰 봐야 한다(다르면 대본 파일만 고치면 된다).
- 사진이 잘 맞는 서연 3·하은 3·소민 3 도 같은 방식으로 켤 수 있다(대본 순서만 바꾸면 된다).

## 다음 세션이 알아야 할 것

- **배포 순서는 상관없다.** 옛 앱은 새 칸을 모르고 지나가며 순서가 바뀐 세 편을 기존 화면으로 그린다.
  새 앱은 layout 이 없으면 기존 화면이다.
- 끄는 법: 대본(`api-server data/approved_stage_stories.json`)에서 그 스테이지의 `"layout": "photo_chat"` 을 지우고 배포.
- 서버는 `timing` 키를 정해진 목록만 받는다(`STAGE_INTRO_TIMING_KEYS`). 키를 늘리면 명세와 세 앱의 기본값 표도 같이 고친다.
- 디버그로 바로 열기:
  - WEB `/dev/stage-intro?character=sera&stage=2&layout=photo_chat&open=1`
  - iOS `SIMCTL_CHILD_DOKILABS_DEBUG_SCREEN=photo-chat-sera-2 xcrun simctl launch <udid> com.dokilabs.dokilabs`
  - Android `adb shell am start -n com.dokilabs.android/.MainActivity --es qa_stage_intro sera-2`
- 플랫폼별로 시안과 다른 점: Android 는 백그라운드에서 연출이 멈추지 않고, Android 11 이하는 자막 뒤 흐림 대신
  반투명 검정, 채팅 입력창 글자 없음. iOS·Android 의 "받기" 실제 탭과 동작 줄이기는 기기에서 확인하지 못했다.
- 웹 단위 테스트는 Node 24(.nvmrc)에서 돈다. 이 맥 기본 Node 20 에서는 원래 안 돈다.
