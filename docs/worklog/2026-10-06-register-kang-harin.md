# 강하린(치어리더) 등록 — 2026-10-06

## 무엇을 바꿨나
마이그레이션 `116_register_kang_harin` 으로 캐릭터와 관계 단계 3개를 **내린 채로** 등록하고,
만남 전 이야기 3단계(`data/approved_stage_stories.json`)와 프로필 카드(`data/character_profile_cards.json`, ko)를 넣었다.

## 왜
새 캐릭터 요청. 윤채린(109)과 같은 절차 — 사진·영상·음성·chat-svc 대화 콘텐츠가 없으므로
`is_active`·`call_enabled`·`chat_enabled` 모두 false.

- 1단계: 홈경기 응원석 — 동작을 틀리는 나를 단상에서 발견
- 2단계: 연습 끝난 밤, 체육관 앞 편의점 벤치(카톡 메시지로 연락)
- 3단계: 시즌 마지막 홈경기 뒤 빈 야구장 응원단상

## 지금 진행 중인 것 / 켜려면
1. 프로필 사진·탐색 영상·단계 영상(`scripts/set_profile_photos.py`, `scripts/load_character_media.py`)
2. 통화 클립 세트(`data/call_clips.json` + 배포 잡)
3. chat-svc 페르소나·챕터 3개 — 아래 UID 를 그대로 적는다(손으로 짓지 않는다)
4. 그다음 is_active → call_enabled·chat_enabled 를 켜는 마이그레이션

## 다음 세션이 알아야 할 것
- UID(uuid5, NAMESPACE_URL): 캐릭터 `904e0558-b2d9-5928-ad8f-eca044922d80`,
  단계 1 `6b874d39-e99c-55a0-b051-864b04ac9075`, 2 `3ad85a55-6810-5563-b05f-4db84af453b4`,
  3 `ebf74ee9-41e7-56b1-bbd1-53c7e0321af0`
- 빈 DB 에서는 등록하지 않는다(109 와 같은 이유). 이야기·카드 로더는 handle 이 없으면 건너뛴다.
- 영어·일본어 카드는 아직 없다(남규리와 같다). 한국어로 떨어진다.
