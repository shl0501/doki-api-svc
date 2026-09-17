# 쇼츠·갤러리 유료 표시

## 무엇을 바꿨나

`shorts` · `gallery` 두 표에 `access_tier`('free'|'paid') 와 `unlock_cost`(크레딧, free 면
NULL) 를 더했다. 목록 응답(`GET /api/v1/shorts`, `GET /api/v1/characters/{id}/gallery`)에
`is_paid` · `unlock_cost` 로 나간다.

- `alembic/versions/056_paid_content_flag.py` (신규)
- `alembic/versions/080_merge_paid_content_heads.py` (최신 스키마 체인과 합류)
- `app/models/media/access_tier.py` (신규, `ContentAccessTier`)
- `app/models/shorts/shorts.py` · `app/models/gallery/gallery.py`
- `app/api/schemas/shorts.py` · `app/api/schemas/gallery.py`
- `app/api/routes/shorts.py` · `app/api/routes/gallery.py`

## 왜

유료라는 개념이 지금까지 채팅 사진(`character_photo.access_tier`)에만 있었다. 어휘를
그대로 가져다 쓴 것은 나중에 쇼츠·갤러리에도 해금을 붙일 때 사진 쪽 흐름
(`member_photo_unlock`)을 그대로 본뜨기 위해서다. 다만 `PhotoAccessTier` 를 재사용하지는
않았다 — 그쪽은 결제가 걸린 길이라 이름을 옮기는 것만으로 건드릴 이유가 없는 코드를
건드리게 된다.

갤러리는 **게시글 단위**로 표시한다. 그리드에서 잠금이 그려지는 자리가 게시글 한 칸이라,
장 단위로 나누면 한 칸에 유료·무료가 섞여 무엇을 그릴지 정할 수 없다. 장 단위가
필요해지면 `gallery_media` 에 같은 컬럼을 더한다.

## 지금 진행 중인 것 — 다음 사람이 이어받을 자리

**여기까지는 표시까지다. 잠금 자체는 아직 없다.**

- 해금 기록 표가 없다. 사진의 `member_photo_unlock` 에 해당하는 것이 쇼츠·갤러리에는
  없으므로, 서버가 `access_tier='paid'` 만 보고 URL 을 숨기면 **크레딧을 쓴 사람도 다음
  접속에 다시 잠긴다.** 그래서 지금은 응답의 URL 을 그대로 내려주고 가림은 클라이언트가
  한다.
- 유료로 **표시할 수단**(백오피스 화면·API)도 아직 없다. 값을 넣으려면 지금은 SQL 로
  직접 UPDATE 해야 한다.

## 다음 세션이 알아야 할 것

- **로컬 DB(localhost:5432/dokilabs)에 056 이 이미 적용돼 있다.** 스크래치 sqlite 로
  돌리려 했는데 `alembic/env.py` 가 `DATABASE_URL` 환경변수를 보지 않고
  `app.config.get_settings()` 를 읽는다. 추가 컬럼 둘뿐이고 기존 69개 쇼츠 · 64개 갤러리는
  전부 `free` 로 남았다(확인함). 운영 DB 는 건드리지 않았다.
- 되돌리기: `uv run alembic downgrade 079_video_chatting_status_check`. 어떤 게시물을 유료로
  표시했는지는 잃는다(전부 무료로 돌아간다). 결제 원장과는 무관하다 — 이 컬럼으로 돈이
  오가지 않는다.
- `python scripts/llmwiki validate` 가 실패하지만 **이 변경 이전부터 실패한다**
  (`llmwiki/raw/2026-07-15-chat-v1-1-bubble-split-task-1.md` 의 related_docs 가 없는 파일을
  가리킨다). `uv run pytest` 는 643 통과 · 10 스킵으로 통과한다.
- `docs/schema.sql` 은 갱신하지 않았다. 이미 055(`sort_order`)부터 뒤처져 있는 참조 문서라
  이번 것만 넣으면 오히려 어긋난다.
