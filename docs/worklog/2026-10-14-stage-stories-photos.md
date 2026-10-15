# 2026-10-14 · 만남 전 이야기 — 서지안·남규리·윤서린·정다온 사진 포함 확정본

## 무엇을 바꿨나
- `data/approved_stage_stories.json` 12개 단계(ko) 교체: seo-jian 1~3(옆집 배우 지망생 새 컨셉), yoon-chaerin 1~3, yoon-seorin 1~3, jung-daon 1~3. 셋 다 `photos_pending` 을 벗고 사진 3장씩.
- seo-jian·yoon-chaerin 은 en·ja·hi 도 교체(18개). 윤서린·정다온은 지금처럼 ko 만.
- `data/stage_intro_uploads` 새 사진 36장.
- 테스트: 사진 대기 단계가 이제 없다(`pending == set()`).

## 왜
사용자가 image-pipeline `story_studio` 체험 화면에서 10명 이야기를 확정하고 빈 사진을 모두 채웠다("스토리 main 에 올리고").

## 원본과 다른 점 (상호작용)
체험판(`story_studio/*.json`)에는 상호작용 필드가 있다(쪽지 note · 알림 재촉 banner_nudge · 벨 tap · 카드 cards · 지운 메시지 deleted · 프로필 view).
앱 렌더러가 아직 지원하지 않으므로 **여기에는 뺀 판을 넣었다.**
- 필드는 뺐다. 그림·글은 그대로라 상호작용 없이도 이야기가 이어진다.
- 상호작용 전용 패널은 뺐다: 지운 메시지 말풍선(정다온 3), 카드 고르기와 바로 앞 안내 메시지(정다온 2).
- 그래서 이서연 2·한소민 3 은 지금 판 그대로다(체험판과 다른 건 상호작용뿐).

## 지금 진행 중인 것
- 상호작용을 iOS·AND·WEB 렌더러와 이 스키마에 넣는 일(frontend PR #135 와 함께). 그때 체험판에서 다시 내보낸다.

## 다음 세션이 알아야 할 것
- 원본은 image-pipeline `story_studio/<handle>.json` 이다. 여기를 손으로 고치면 다음 내보내기에서 덮인다.
- 사진 URL 은 `stage_intro_uploads/<dev id>-<md5>.png` 의 md5 로 정해진다.
