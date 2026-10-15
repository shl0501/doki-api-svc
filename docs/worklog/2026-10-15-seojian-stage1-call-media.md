# 2026-10-15 · 서지안 1단계 통화 영상(e51)·미리보기·대표 사진

## 무엇을 바꿨나
- `data/call_clips.json` 에 seo-jian 1단계 e51 세트(38편, live, `retire_other_generations` + `retire_all_play_types`) 추가. 파일은 `data/call_clip_uploads/seo-jian/s1/e51/`.
- `scripts/load_call_clips.py`: 세트 옵션 `retire_all_play_types` 추가 — 켜면 옛 세대의 speaking·action 까지 전부 내린다. 테스트 1개 추가.
- `scripts/load_character_media.py`
  - 대표 사진(PROFILE_PHOTO): 1단계 통화 영상 참조 사진으로 교체(`seo-jian-286d83a8…`, 9:16). 예전 값 `seo-jian-dcef52d8…`(연습실 거울 셀카).
  - 1단계 미리보기(STAGE_PREVIEW 1) 추가(`seo-jian-b0e20edb…`, 6초).

## 왜
서지안이 옆집 배우 지망생 컨셉으로 바뀌었다(10-14 이야기 확정본). 1단계 통화 영상을 새 참조 사진(image-pipeline `inputs/sjian_s1_good_916.png`·`_bad_916.png`)으로 다시 만들었고, 사용자가 검수 후 "지금걸로 ㄱ", 대표 사진도 그 사진으로 바꾸라고 했다.
캐릭터 성격·단계 맞춤 지시(STAGE_NOTES·CLIP_NOTES `sjian_s1`)를 넣어 생성했다.
옛 1단계 영상은 예전 컨셉·다른 사진이라 새 세트와 이어 붙일 수 없다. 사용자 지시: "싹다 내려"(말하기 영상은 쓰지 않음). 그래서 speaking·action 도 내린다. S3·DB 행은 지우지 않고 retired 로만 바꾼다.

## 지금 진행 중인 것
- 2·3단계 통화 영상은 새 컨셉으로 아직 안 만들었다. 2·3단계는 예전 영상이 그대로 나간다.
- 탐색 대표 영상(EXPLORE_VIDEO)·1단계 사진(STAGE_PHOTO)은 손대지 않았다.

## 다음 세션이 알아야 할 것
- 배포 잡이 서지안 1단계의 다른 세대(옛 v1) live 클립을 종류 상관없이 전부 retired 로 내린다(speaking·action 포함). 되돌리려면 이 세트의 `status` 를 draft 로 바꿔 배포한다 — 이 세트가 내린 클립이 다시 live 가 된다.
- 대표 사진을 되돌리려면 ENTRIES 의 폴더 이름을 예전 값으로 바꾼다(줄을 지우면 안 바뀐다).
