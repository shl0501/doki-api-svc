# api-svc 기술 부채 대장

조사일 2026-09-06, HEAD `439eb53`. chat-svc `docs/tech-debt.md` 와 같은 규약을 쓴다 — 항목마다
근거 경로를 적어 처리할 때 다시 조사하지 않게 하고, 상태는 `미착수` / `진행` / `완료(커밋)` 으로
갱신한다. 처리한 항목은 지우지 말고 완료 표시만 한다.

## D. 제품 판단 필요 — 결정 뒤 실행

| # | 대상 | 조치 | 근거 | 상태 |
|---|---|---|---|---|
| D1 | 관계 진행의 저장 정본이 **배열 위치 정수**(`member_character.stage`)다. 챕터 UID 집합으로 바꾼다 | 아래 상세 | 아래 상세 | 미착수 |

### D1. 진행 정본을 위치 정수에서 챕터 UID 집합으로

**지금 모양.** ADR-0017 이 관계 진행의 정본을 api-svc 로 옮겼는데, 저장되는 값은 회원×캐릭터당
정수 하나(`member_character.stage`)이고 그 의미는 "게이트 챕터 배열에서의 위치"다.

- 쓰기: `app/services/character/relationship.py:156` `apply_settlement` 가 정산된 챕터 UID 를
  `chapter_catalog.gated_index`(`app/services/character/chapter_catalog.py:43`)로 배열 인덱스로
  바꿔 `advance_stage(to_stage=index + 1)`(`relationship.py:226`)로 저장한다.
- 읽기: `chapter_catalog.chapter_for_stage`(`chapter_catalog.py:22`)가 `stage` 를 다시
  배열 인덱스로 써 `gated[stage]` 를 "지금 열 챕터"로 돌려준다. 호출자는
  `app/services/character/chat_svc.py:360`·`:365`·`:597`.
- 같은 커밋(`3b5b26d`, 2026-09-05)이 만든 `member_chapter_settlement`(alembic
  `055_member_chapter_settlement.py`, 모델 `app/models/member/member_chapter_settlement.py`)는
  회원·캐릭터·`chapter_uid`·`run_id`·`outcome` 을 행으로 갖는데, 커밋 본문이 이것을 "멱등키,
  부수적으로 PASS run id 를 남긴다"로 위치시켜 **정본이 아니라 부속물**로 취급한다.
- 두 번째 커밋 `91d9d9c`(같은 날 20:40)가 첫 커밋의 결함(정산 건수로 `stage + 1`)을 고치면서
  `gated_index` 를 추가해 UID→위치→정수→위치→UID 변환을 양방향으로 굳혔다. 같은 커밋 안에서
  조상 run 은 UID 원장(`last_passed_run_id`, `relationship.py:232`)으로 풀고 다음 챕터는 위치로
  푸는, 두 방식이 나눠 쓰인다.

**왜 부채인가.** 정수는 "무엇을 했는가"가 아니라 "편성에서 어디에 있는가"라서, 편성이 바뀌면
저장값의 의미가 같이 바뀐다.

- 라이브 캐릭터의 챕터 사이에 게이트 챕터를 끼워 넣으면 단계 2 회원이 다른 챕터에 도전 중인
  것으로 바뀐다(깬 챕터 재도전 또는 안 깬 챕터 건너뛰기).
- 게이트 챕터를 빼면 단계 3 회원이 게이트 개수 밖으로 나가 자유대화가 의도치 않게 열린다.
- 분기 편성(같은 위치에 챕터 둘)은 인덱스로 표현할 수 없다. ADR-0017 Reconsider When 의
  "분기 편성" 항목이 이것이다.
- chat-svc 는 ADR-0017 §5 로 "편성 배열의 위치를 읽지 않는다"를 기계적 가드로 걸어 위치 읽기를
  전부 지웠다(`67559d0`). 편성이 바뀌어도 chat-svc 는 영향이 없고, 시스템에서 가장 먼저 틀린
  답을 내는 곳이 이 함수 하나가 된다.
- chat-svc 는 정산에 `settlement.targetStage`·`relationship.stage`(STRANGER/ACQUAINTANCE/
  FLIRTING/DATING 문자열)를 실어 보내는데, `chat_svc.py:135-138` 은 그것을 **로그에만 찍고
  버린다**. 콘텐츠가 이미 말해 주는 사실을 위치로 다시 계산하는 셈이다.

**정석 모양(제안).** 정본은 회원×캐릭터별 **PASS 한 챕터 UID 집합**이고, 나머지는 파생이다.

| 파생값 | 계산 |
|---|---|
| 다음에 열 챕터 | 편성을 순서대로 보며 선행이 전부 집합에 있는 첫 미통과 챕터 |
| 자유대화 해금 | 게이트 챕터 UID 가 전부 집합에 있는가 |
| 조상 run (`carryoverFromRunId`) | 그 챕터의 최근 PASS run — 지금도 `last_passed_run_id` 가 이렇게 한다 |
| 표시용 `stage` | 집합의 챕터들이 가진 `targetStage` 최고값, 또는 개수. 뱃지·클립 세트·말투 밴드가 읽는다 |

새 테이블은 필요 없다. `member_chapter_settlement` 가 이미 그 집합이다(`outcome = 'PASS'` 행의
`chapter_uid`). 그 테이블을 정본으로 **읽기 시작**하고 `member_character.stage` 를 파생 캐시로
강등하면 된다.

**바꾸려면 걸리는 것.**

- `stage` 정수 소비자 9개 파일: `app/api/routes/characters.py:337`, `app/api/routes/clip_usage.py`
  (7곳), `app/api/routes/conversations.py:211`, `app/api/schemas/conversation.py:103`,
  `app/services/character/character_get.py`(5곳), `app/services/character/clip.py`(9곳),
  `app/services/character/media.py:32,156`. 전부 표시·선택용이라 파생값으로 대체 가능하다
  (ADR-0017 Decision Rationale 셋째 항목이 이미 그렇게 진단했다).
- 백필: 055 이전 정산은 `member_chapter_settlement` 에 행이 없어 `stage` 만 남아 있을 수 있다.
  초기 한 번만 "stage n 이면 게이트 1..n 을 PASS 로 간주"로 위치 변환을 하고, 이후에는 집합이
  정본이다. dev 회원 수가 적어 비용은 작다.
- 문서: ADR-0017 Decision §1 정본 표의 "관계 진행 정도(단계, 통과한 챕터, …)"를 "통과한 챕터
  UID 집합이 정본, 단계는 파생"으로 고친다. §7 의 판별자 서술은 그대로다.
- chat-svc 변경 없음. 지금 진행 중인 playthrough 은퇴(chat-svc 0004·0005)와 독립이라 api-svc
  단독으로 할 수 있다.

**지금 안 해도 되는 이유.** 현재 편성은 캐릭터마다 게이트 3개 선형 하나뿐이고, 그 조건에서는
위치와 UID 집합이 같은 답을 낸다. 편성을 바꾸거나 분기를 넣으려 할 때 **먼저** 처리해야 하는
선행 작업이다. ADR-0017 Reconsider When 이 그 조건을 이미 적어 두었다.

**출처.** 2026-09-06 chat-svc playthrough 이력 조사(제품·프로세스 관점)에서 도출. 도입 커밋
`3b5b26d`·`91d9d9c`(author YHK, co-author Claude Opus 5, 같은 세션).

## 검증 명령

```bash
# 위치 읽기 지점 — 이 세 함수가 사라지거나 파생값 계산으로 바뀌면 D1 완료
grep -n 'gated\[stage\]\|def gated_index\|def chapter_for_stage' app/services/character/chapter_catalog.py

# stage 정수 소비자 현황
grep -rn '\.stage\b' app --include='*.py' | grep -v test | grep -v 'entry_stage\|target_stage'

# 정본 후보 테이블의 PASS 행이 곧 진행 집합이다
grep -n 'chapter_uid\|outcome\|UniqueConstraint' app/models/member/member_chapter_settlement.py
```
