# 정다온 2·3단계 통화 영상·단계 미리보기·사진, 컵 홀더 설정 제거

## 무엇을 바꿨나

feat/daon-stage23-call-media 브랜치 커밋 한 개. 배포 잡이 dev 에 올린다.

- `data/call_clip_uploads/jung-daon/s2|s3/e51/` 감정 영상 38편씩 + `data/call_clips.json` 세트 2개
- `scripts/load_character_media.py` — 2·3단계 단계 사진 교체, 2·3단계 단계 미리보기(6초), 1~3단계 성공·실패 결말 영상(6초) 추가
- `data/approved_stage_stories.json` — 정다온 1~3단계 소개 이야기를 최신본으로 교체
- `data/character_profile_cards.json` — 정다온 카드에서 컵 홀더 손글씨 설정 제거

## 왜

- 사용자가 2단계 공원 벤치, 3단계 한강 노을 사진을 새로 지정했다. #133 에 들어간 2·3단계 사진(284a…, 3b9e…)은
  그 전 후보라 바꿨다. 통화 영상도 이 두 사진으로 만들었다.
- 사용자 지시로 "컵 홀더에 뭔가 적는" 모티프를 이야기·프로필 전부에서 뺐다. 태그 4개 규칙 때문에
  `손글씨` 자리에 `말대신커피` 를 넣었다.
- 2·3단계 영상은 처음으로 단계별 동작 메모(2단계 절제·3단계 더 가깝게)를 붙여 만들었다.

## 지금 진행 중인 것

- 캐릭터는 여전히 비활성(is_active·call_enabled·chat_enabled false)이다. 공개 여부는 별도 결정.
- 소개 이야기는 `photos_pending: true` 라 PHOTO 패널이 빠진 채 들어간다. 이야기용 사진(s1_a 등)이 다
  준비되면 `stage_intro_uploads` 로 올리고 pending 을 푼다.

## 다음 세션이 알아야 할 것

- `tools/export_call_clip_bundle.py`(image-pipeline)는 숫자 id 만 받는다. 정다온은 handle(`jung-daon`)
  기반이라 임시 숫자 id 로 내보낸 뒤 폴더·`character_handle` 로 바꿔 넣었다.
- 원본 저작 파일은 image-pipeline `story_studio/jung-daon.json`. 여기 JSON 을 손으로 고치면 다음 동기화 때 덮인다.
- 되돌리기: 단계 사진은 ENTRIES 의 폴더 이름을 예전 키(284a…, 3b9e…)로 되돌린다. 영상 세트는
  `call_clips.json` 에서 s2·s3 세트를 빼고 배포한다.
