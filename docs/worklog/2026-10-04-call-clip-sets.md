# 2026-10-04 통화 영상 세트를 배포 잡으로 올린다 · 감정 51편 이름

## 무엇을 바꿨나

- 배포 잡 `call-clips`(`scripts/load_call_clips.py`), 빈 목록 `data/call_clips.json`,
  `data/call_clip_uploads/`. Dockerfile 이 둘을 이미지에 싣는다.
- `clip_taxonomy` 에 새 감정 20종 + 강한 버전 3종, `base_key` 가 `_2`·`_3` 을 뗀다.
- 클립 선택 모델이 실패할 때의 보수 규칙에 새 이름을 더했다.

커밋 해시는 PR 본문(브랜치 `feat/emotion51-call-clips`). image-pipeline 쪽 짝:
`docs/emotion51-pipeline.md`, `tools/build_emotion51_catalog.py`, `tools/export_call_clip_bundle.py`,
`prompts/emotion-clip-prompt.md`.

## 왜

- 어드민은 backoffice 로 분리돼 배포되지 않았고, 생성하는 맥은 dev DB·버킷에 쓸 수 없다.
  쇼츠와 같은 방식(레포 묶음 + 배포 잡)으로 올리기로 사용자가 정했다.
- 새 51편 이름 대부분이 감정 분류에 없어 그대로 올리면 자동으로 안 나오고 행동 버튼에 뜬다.

## 지금 진행 중인 것

- 영상은 아직 없다. 목록이 비어 있어 이 배포로는 아무것도 등록되지 않는다.
- good↔bad 상태 전환 규칙은 정의되지 않았다.
- **OpenAI 크레딧 소진(429)으로 클립 선택 모델이 실패 중이다.** 그동안 감정 영상은 보수 규칙으로만
  고른다(욕설·슬픔·사과·놀람·쑥스러움·기쁨·걱정). 평범한 말에는 아무 영상도 안 나온다.

## 다음 세션이 알아야 할 것

- 세트를 올리는 법: image-pipeline `tools/export_call_clip_bundle.py --api-svc <이 레포>` → PR → 배포.
  처음엔 `status: draft`. dev 에서 확인한 뒤 `live` 로 바꿔 다시 배포하면 공개되고 같은 단계의 옛
  대기·반응·followup 이 retired 된다(말하기·행동 버튼은 남는다).
- **되돌리기**: 그 세트의 `status` 를 `draft` 로 돌려 배포한다. 그 세트가 내린 클립만 되살린다
  (`character_clip.meta.retired_by`). S3 파일은 지우지 않는다.
- 반영을 확인한 세트의 `data/call_clip_uploads/...` 파일은 지운다. 잡은 S3 에 이미 있으면 파일 없이 통과한다.
- S3 키에 세대(`__e51`)가 붙는다. 같은 clip_key 로 덮지 않는다(CDN 1년 캐시).
