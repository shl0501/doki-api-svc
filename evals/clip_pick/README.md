# clip pick 평가 세트

영상통화에서 캐릭터가 말을 마친 뒤 틀 감정 클립을 고르는 선택기
(`app/services/character/clip_picker.py`, 라우트 `POST /characters/{id}/followup-clip`)를
모델별로 같은 잣대로 비교하는 세트다. 모델을 갈아 끼울 때마다 이 세트로 다시 돌린다.

## 구성

| 파일 | 내용 |
|---|---|
| `cases.jsonl` | 통화 대화 68개. `{id, character_id, stage, category, user, reply, intent}` |
| `golden.jsonl` | 케이스마다 정답. `{id, best, acceptable, reason}` — `acceptable` 은 best 를 포함한 자연스러운 대안 전부 |
| `run_eval.py` | 러너. 운영 `pick_clip` 을 그대로 불러 채점한다 |
| `results/` | 실행 결과(`<모델>-<날짜>.jsonl` 원자료, `.md` 요약, `compare-*.md` 비교표) |

### 케이스 분포

- 세트: `data/call_clips.json` 의 live 세트 11개(캐릭터 9 남규리 1·2·3단계, 10 강하린 1·2·3,
  11 한지우 1·3, 12 윤서린 1·2·3)에 6~7개씩.
- 정답 none(평범한 말) 16개 = 23.5%.
- 감정 52개: 기쁨·축하 3, 설렘·부끄러움·애정 5, 삐짐·서운함 4(반어 '괜찮아' 2·질투 1 포함),
  화남 3(욕설 2·직업 무시 1), 슬픔·위로 4, 놀람 3(무거운 소식 1), 걱정 3, 사과 3, 장난·능청 4
  (반어 '뭐야 그게'=웃음 1, '뭐래'=장난 1), 어이없음 2('뭐야 그게'=헛웃음 1), 경계 2, 고마움 2,
  토닥임 2('괜찮아'가 진짜 괜찮음 1), 그리고 감탄·머쓱·못마땅·응원·안도·피곤·반가움·궁금함·
  공감·아쉬움·기대·빵 터짐 각 1.
- 말투: 1단계는 존댓말, 2·3단계는 반말. 실제 통화처럼 짧은 구어체.

### 정답을 만든 방법

Claude Opus 가 운영 프롬프트가 보여 주는 후보 목록(세트별 `use_when`·설명)을 보고
**어떤 모델 결과도 보기 전에** 케이스와 정답을 함께 썼고, 그 상태로 먼저 커밋했다
(`git log -- evals/clip_pick/golden.jsonl` 의 첫 커밋이 결과 커밋보다 앞선다).
모델 결과를 본 뒤 정답을 고치지 않았다. 다른 모델 평가에도 그대로 다시 쓴다.

정답 기준:

- `best` 는 후보의 '이럴 때'와 '틀지 않는다' 문구를 따른다(예: 합격 소식의 '진짜요?!' 는
  surprised 가 아니라 joy — surprised 문구가 "좋은 소식이 핵심이다 → joy" 라고 밀어낸다).
- `acceptable` 에는 화면에 나가도 어색하지 않은 것만 넣는다. 같은 감정의 변형(`_2`),
  진입 상태만 다른 판(`_good`/`_bad`)은 문구가 세기를 가르지 않으면 함께 넣었다.
- none 케이스는 대부분 `acceptable = ["none"]` 이다. 근황·정보 교환처럼 감정이 실리지
  않은 말에 몸짓이 나가는 것을 오답으로 본다(glad 문구의 "대화가 그냥 즐겁다 → 영상 없이 idle").

## 러너가 하는 일

운영과 다른 것은 **모델 클라이언트**와 **설정 두 값**(판단문 끔, 타임아웃)뿐이다.

1. 후보 pool 을 `data/call_clips.json` 에서 라우트와 같은 규칙으로 만든다 — reaction →
   followup → action 순, 각 묶음 안은 clip_key 순(운영 `list_clips` 정렬), 유료·성인 제외,
   `clip_taxonomy.clip_mode(key, pick_role) == "emotion"` 만, `use_when` 은 `clip_use_when`.
   (DB 를 읽지 않는다. 운영 DB 와 이 파일이 어긋나 있으면 결과도 어긋난다.)
2. 맥락은 라우트와 같은 두 줄 `유저: …` / `캐릭터가 방금 한 말: …` (유저 말은 라우트의
   `_clip_context_user_message` 를 거친다).
3. 운영 `pick_clip(role="followup", allow_none=True, recent=(), banned=())` 을 그대로 부른다.
   프롬프트(`_build_system_prompt`)·파싱·`_apply_rules`·실패 폴백은 전부 운영 코드다.
4. 실제 지연을 끝까지 재려고 호출 상한은 30초로 둔다. 운영 2.5초 제한은 잰 지연으로 다시
   적용해 `final_at_2_5s`(넘기면 운영의 규칙 폴백 결과)로 따로 집계한다.
5. 레이트리밋(429)만 지수 백오프로 다시 시도한다. 그 밖의 실패가 성공 없이 3번 나면
   나머지 호출을 하지 않는다(프로토콜·모델 이름 오류로 헛호출하지 않게).

### 공급자·프로토콜

| `--provider` | base URL | 키 환경변수 |
|---|---|---|
| `opencode` | `https://opencode.ai/zen/v1` | `OPENCODE_API_KEY` |
| `gemini` | `https://generativelanguage.googleapis.com/v1beta/openai/` (운영 `gemini_base_url` 기본값) | `GEMINI_API_KEY` |

`--protocol auto`(기본)는 모델에 따라 고른다.

- `chat` — OpenAI 호환 chat completions. 운영과 **같은 클라이언트 클래스**
  (`AsyncOpenAICompatibleLLMClient`, 재시도 0, `reasoning_effort` 처리 동일)를 쓴다.
  운영 gemini 경로가 이것이다.
- `systemone` — `jev-*`. OpenCode 는 jev 를 chat completions 로 받지 않는다
  (`400 ModelProtocolUnsupported`). jev 는 글을 생성하지 않고 TypeSafe System One
  Choice 질문에 **선택지별 확률**로 답하는 분류 모델이다. 러너는 운영
  `_build_system_prompt` 가 만든 프롬프트를 실행 시점에 해체해 질문으로 옮긴다
  (머리말 → `instructions`, 출력 형식 줄은 뺌 / 후보 줄 → 그 키의 `criteria` /
  allow_none 문구 → `criteria["none"]`, jev 가 앞 선택지에 쏠리는 성질이 있어 맨 뒤 /
  맥락 두 줄 → `state`). 확률이 높은 순으로 0.05 이상인 것 최대 3개를 운영 형식
  `1위: …` 텍스트로 바꿔 돌려주고, 파싱·규칙은 운영 코드가 처리한다. 1위가 none 이면 그 한 줄만.
  원래 확률·confidence 는 결과 `systemone` 필드에 남는다.
- `google` — OpenCode 의 `gemini-*`. OpenCode 는 gemini 도 chat completions 로 받지 않아
  네이티브 `:generateContent` 로 부른다. 시스템 프롬프트·맥락은 운영과 똑같이 보내고,
  `--reasoning-effort none` 은 `thinkingBudget: 0` 으로 옮긴다.

## 지표

| 지표 | 정의 |
|---|---|
| top1 정확 | 최종 선택 == `best` |
| top1 감정군 일치 | `clip_taxonomy.base_key` 로 변형·good/bad 를 떼고 같은 감정(none 은 none 끼리) |
| top1 허용 | 최종 선택 ∈ `acceptable` — **주 지표** |
| top1 허용 — 2.5초 제한 적용 | 2.5초를 넘긴 호출을 운영처럼 규칙 폴백으로 바꾼 뒤의 top1 허용 |
| top3 적중 | 운영 파서가 정리한 순위 3개 중 `acceptable` 이 하나라도 있음 |
| none 정밀도 / 재현율 | 정답 none 기준. 정밀도 = none 이라 한 것 중 정답 none, 재현율 = 정답 none 중 none 이라 한 것 |
| 감정 vs none 혼동표 | 정답(none/감정) × 예측(none/감정) |
| 형식 오류 | 응답에 `N위` 줄이 하나도 없음(운영 파서가 아는 키를 아무 데서나 주워 쓴다) |
| 목록 밖 키로 무작위 폴백 | 순위 줄은 있는데 키가 전부 후보 밖이라 운영이 무작위로 떨어짐 |
| 지연 p50/p90/max · 2.5초 초과 | 성공한 호출의 실제 왕복 시간. 초과 비율에는 실패도 넣는다 |

## 실행

```bash
# 키는 환경변수로만. 파일에 적지 않는다.
uv run python evals/clip_pick/run_eval.py --check                      # 케이스·정답 키 검증(호출 없음)
uv run python evals/clip_pick/run_eval.py --provider opencode --model jev-1.13
uv run python evals/clip_pick/run_eval.py --provider opencode --model gemini-3.5-flash-lite --reasoning-effort none
uv run python evals/clip_pick/run_eval.py --compare evals/clip_pick/results/a.jsonl evals/clip_pick/results/b.jsonl
```

### 운영 모델(gpt-4.1-nano) 돌리기

`app/config.py` 기본값은 gemini-3.5-flash 지만 **dev·prod·local 의 env 가 덮어써서 실제로는
`CLIP_PICK_LLM_PROVIDER=openai`, `CLIP_PICK_LLM_MODEL=gpt-4.1-nano` 로 돈다**(env 레포 확인,
2026-10-12). 비교 기준은 이 nano 다. 프롬프트는 모델과 상관없이 `clip_picker._build_system_prompt`
하나이고, nano 는 생각을 하지 않는 모델이라 `reasoning_effort` 를 보내지 않는다.

이 PR 을 만든 환경에는 OpenAI 키가 없어 돌리지 않았다. 키가 있는 셸에서:

```bash
export OPENAI_API_KEY=...   # 출력·기록되지 않게 주의
uv run python evals/clip_pick/run_eval.py --provider openai --model gpt-4.1-nano --concurrency 4
uv run python evals/clip_pick/run_eval.py --compare \
    evals/clip_pick/results/gpt-4.1-nano-<날짜>.jsonl \
    evals/clip_pick/results/jev-1.13-2026-10-12.jsonl
```

config 기본값인 gemini-3.5-flash 를 돌리려면 `--provider gemini --model gemini-3.5-flash
--reasoning-effort none` 에 `GEMINI_API_KEY`.

케이스 수(68)만큼만 호출한다. 실행한 셸 디렉터리에 `.env` 가 있으면 Settings 가 그걸 읽지만,
러너가 쓰는 설정은 판단문·타임아웃 두 값뿐이고 둘 다 러너가 덮어쓴다.

## 결과 (2026-10-12, 68케이스)

| 지표 | jev-1.13 | jev-1.13-free | gemini-3.5-flash-lite (참고) |
|---|---|---|---|
| top1 정확 | 75.0% (51/68) | 73.5% (50/68) | 72.1% (49/68) |
| top1 감정군 일치 | 77.9% (53/68) | 76.5% (52/68) | 73.5% (50/68) |
| **top1 허용** | **80.9% (55/68)** | 79.4% (54/68) | 77.9% (53/68) |
| top1 허용 — 2.5초 제한 | 80.9% | 79.4% | 77.9% |
| top3 적중 | 97.1% (66/68) | 97.1% (66/68) | 82.4% (56/68) |
| none 정밀도 | 100% (4/4) | 100% (3/3) | 100% (4/4) |
| none 재현율 | 25.0% (4/16) | 18.8% (3/16) | 25.0% (4/16) |
| 감정 케이스 허용 | 51/52 | 51/52 | 49/52 |
| 형식 오류 / 목록 밖 | 0 / 0 | 0 / 0 | 10 / 1 |
| 지연 p50 / p90 / max | 0.56 / 0.86 / 1.21s | 0.53 / 0.84 / 1.02s | 1.06 / 1.32 / 1.80s |
| 2.5초 초과 | 0% | 0% | 0% |

`gemini-3.5-flash-lite` 는 **운영 모델(gpt-4.1-nano)이 아니다.** OpenCode 경유 참고값이다.
프로토콜도 다르다(jev 는 Choice 확률, gemini 는 운영 텍스트 프롬프트).

읽을 것:

- **세 모델 모두 약점이 '평범한 말'이다.** 정답 none 16개 중 none 이라 한 것이 3~4개뿐이다.
  근황·정보 교환에 rapport(공감)·worried·expectant·curious 를 붙인다. 감정이 뚜렷한
  52개는 jev 가 51개를 허용 범위로 골랐다.
- jev 의 오답 13개 중 12개가 none 케이스다. jev 는 none 확률을 따로 준다 — 이 결과 파일로
  오프라인 계산하면 "none 확률 ≥ 0.1 이면 none" 규칙에서 jev-1.13 이 허용 62/68, none 재현
  11/16, 감정 오답 1/52 가 된다. **같은 세트로 고른 문턱이라 과적합이다.** 쓰려면 별도
  케이스로 다시 확인해야 한다.
- flash-lite 는 `1위:` 대신 `1:` 로 답하는 형식 오류가 10건이었다. 운영 파서가 첫 키를
  주워 1위는 살지만 2·3위가 사라진다(top3 82%). c66 은 후보에 없는 `praising_good` 을 만들어
  무작위 폴백으로 떨어졌다.
- 지연: jev 는 p90 0.86초·최대 1.21초로 2.5초 제한에 여유가 크다.

`results/compare-2026-10-12.md` 에 케이스별로 갈린 선택이 있다.

## 한계

- **정답을 한 모델(Claude Opus)이 한 번에 만들었다.** 사람 검수가 없고, 케이스도 같은 모델이
  지었다. Opus 가 프롬프트 문구를 읽는 방식에 가까운 모델이 유리할 수 있다.
- 케이스는 지어낸 대화다. 실제 통화 로그(`dokilabs.ai` 의 `ai.clip_pick`)와 분포가 다르다.
  특히 실제 통화의 none 비율·애매한 말은 더 많을 수 있다.
- 맥락은 두 줄뿐이다. 운영도 두 줄이지만, 앞 턴에 따라 답이 바뀌는 감정(relieved 등)은
  이 세트로 충분히 재지 못한다. 단계(관계)는 프롬프트에 들어가지 않아 모델이 알 수 없다.
- 68개라 1케이스가 약 1.5%p 다. 1~2%p 차이는 잡음이다. temperature 0 이어도 공급자 쪽
  비결정성이 있을 수 있어 각 모델 1회만 돌렸다.
- jev 결과는 운영 프롬프트를 Choice 질문으로 옮긴 **어댑터를 거친 값**이다. 운영에 jev 를
  붙이려면 클라이언트가 이 변환을 해야 한다(운영 코드는 chat completions 만 안다).
- 후보는 `data/call_clips.json` 기준이다. 운영 DB 의 클립·문구가 이 파일과 다르면 결과가 다르다.

---

## v2 세트 (2026-10-12, 100케이스)

### 왜 다시 만들었나

v1 정답은 근황·정보 교환 같은 평범한 말을 23.5% `none` 으로, 대부분 `acceptable = ["none"]`
으로 엄격하게 넣었다. 그런데 운영 프롬프트(`_build_system_prompt`)는 **"가장 맞는 것 하나를
고른다"가 기본**이고, none 은 "딱 맞는 몸짓이 하나도 없는 평범한 말"에만 쓰는 예외다.
v1 의 none 재현율이 낮은 것은 모델 탓만이 아니라 정답 기준이 프롬프트 의도보다 엄격했던 탓도
있다. 그래서 프롬프트 의도에 맞춘 새 세트를 따로 만들었다. v1 은 그대로 두고 섞어 비교하지 않는다.

| 파일 | 내용 |
|---|---|
| `cases_v2.jsonl` | 새 통화 대화 100개(v1 과 겹치는 문장 없음). 형식은 v1 과 같다 |
| `golden_v2.jsonl` | 정답. **jev 실행 전에 커밋**(80a4953, 결과 커밋보다 앞) |
| `results/jev-1.13-v2-2026-10-12.{jsonl,md}` | jev-1.13 1회 실행 결과 |

### 정답 기준

- 고를 만한 몸짓이 하나라도 있으면 그것이 `best`. 자연스러운 대안은 전부 `acceptable`.
- `none` 은 어떤 몸짓도 어색할 때만 `best`. 그런 케이스라도 무난한 몸짓이 있으면 `acceptable`
  에 함께 둔다(가만히도 되고 그 몸짓도 됨). 그 몸짓을 `best` 로 올리지는 않는다.
- 일상 대화(안부·일정·맞장구) 26개는 무조건 none 이 아니다. 질문으로 받으면 curious, 같은
  경험 맞장구면 rapport, 첫 인사면 glad 처럼 고를 만한 게 있으면 그걸 정답으로 했다.

### 구성

- 세트 11개에 9개씩(12-3 만 10개). 1단계 존댓말, 2·3단계 반말.
- 일상 26개(26%) — 이 중 `best = none` 14개, 몸짓이 정답 12개(curious 4·rapport 3·expectant·glad·
  joy·wistful·sympathy 각 1).
- `acceptable` 에 none 이 들어간 케이스 21개(best none 14 + 몸짓 best 이면서 가만히도 무난 7).
- 감정 74개: 걱정 6, 놀람 5(무거움 2), 고마움 5, 화남·욕설 4(상처로 받는 것 1), 장난 4,
  슬픔 4(무거움 1), 삐짐 4(반어·질투·부러움·장난 투정), 피곤함 4, 서운함 3(반어 1),
  경계 3, 사과 3, 어이없음 3, 설렘 3(반어 '바보야' 1), 감탄 3(반어 '잘났다' 1), 기쁨 2,
  토닥임 2, 아쉬움 2, 쑥스러움 2, 못마땅함 2, 안도 2, 빵 터짐·응원·궁금함·안쓰러움·애틋함·
  머쓱함·화해·반어 걱정('아주 잘한다') 각 1.

### 결과 — jev-1.13 (systemone, 1회, 동시성 4, 실패 0)

| 지표 | 값 |
|---|---|
| **top1 허용** | **90.0% (90/100)** |
| top1 정확 (== best) | 77.0% (77/100) |
| top1 같은 감정 계열 (`_good`·`_bad`·`_2`·`_strong` 떼고 비교) | 79.0% (79/100) |
| top3 적중 | 96.0% (96/100) |
| 감정 케이스 허용 (best ≠ none) | 97.7% (84/86) |
| none 정답 수 / jev 가 none 이라 한 수 | 14 / 3 |
| none 정밀도 / 재현율 | 100% (3/3) / 21.4% (3/14) |
| 형식 오류 · 목록 밖 · 호출 실패 | 0 · 0 · 0 |
| 지연 p50 / p90 / max | 0.58 / 0.90 / 1.35s |
| 2.5초 초과 | 0 |
| (참고) none 확률 ≥ 0.1 이면 none — top1 허용 | 92.0% (92/100), none 재현 5/14·정밀 5/5, 감정 오답 2개 그대로 |

참고 규칙은 추가 호출 없이 이 결과의 확률로 다시 계산한 값이다. 문턱 0.1 은 v1 에서 고른 값을
그대로 쓴 것이라 v2 에서는 처음 확인하는 셈이다(v1 과 달리 같은 세트로 고르지 않았다).
none 이 top5 밖이면 확률은 top5 최솟값 이하인데, 이번 100건은 그 최솟값이 모두 0.1 미만이라
문턱 계산에 영향이 없다.

감정 종류별(정답 수 / 케이스 수): 일상 18/26, 그 밖의 감정 72/74 — 틀린 감정 케이스는
쑥스러움 v055(sheepish 0.49 vs shy 0.47)와 장난 v076(expectant 0.43, 허용 amused 0.40) 둘뿐이다.

### 읽을 것

- **v1 보다 정답 기준이 프롬프트 의도에 가까워지자 top1 허용이 80.9% → 90.0%** 이 됐다.
  세트가 달라 직접 비교는 아니다.
- 남은 약점은 여전히 '평범한 말'이다. 허용 밖 10건 중 8건이 정답 none 이다. jev 는 근황에
  rapport·sympathy·encouraging·worried 를 붙이고, '자'(tired), '조심하고'(worried) 같은
  단어에 끌린다. 그중 여럿은 정답 쪽이 애매하다(아래).
- 허용 밖 10건 나누기
  - 진짜 오답 6: v005·v029(식사 근황에 rapport — 같은 경험이 아님), v042(외출에 encouraging),
    v067('늦게 자도 되겠네'에 tired), v055(쑥스럽다는 말에 sheepish), v076(장난 받아치기에 expectant).
  - 정답이 애매 4: v049('물 튀지 않게 조심하고' → worried), v056('아침이 바쁘시겠네요' →
    sympathy), v093('일찍 자' → encouraging, 2위 worried 는 허용), v100('이따 봐' → wistful —
    v053 에서는 비슷한 끊는 인사를 wistful 로 정답 처리했다).
  - 같은 계열이라 무방: 허용 밖에는 없다. best 와 다르지만 허용인 13건 중 v057(sorry_good↔bad)·
    v068(hurt_good↔bad) 2건이 같은 계열 변형이다.
- 지연은 v1 과 같은 수준(p90 0.9초)으로 2.5초 제한에 여유가 크다.

### 실행

```bash
uv run python evals/clip_pick/run_eval.py --cases cases_v2.jsonl --golden golden_v2.jsonl --check
uv run python evals/clip_pick/run_eval.py --cases cases_v2.jsonl --golden golden_v2.jsonl \
    --provider opencode --model jev-1.13 --concurrency 4 \
    --out evals/clip_pick/results/jev-1.13-v2-2026-10-12.jsonl
# 레이트리밋으로 일부만 실패했을 때: --only v012,v034 --concurrency 1 --out <다른 파일>
```

### v2 의 한계

- 케이스와 정답을 같은 모델(Claude Opus)이 한 번에 썼다. 사람 검수가 없다.
- 일상 케이스의 best 가 none 인지 몸짓인지는 경계가 흐리다. 위 '정답이 애매' 4건처럼 판정자가
  바뀌면 2~4%p 움직일 수 있다. 끊는 인사(v053 wistful vs v100 none)는 일관되지 않다.
- 1회 실행이다. 100개라 1케이스가 1%p 다.
- 맥락은 두 줄뿐이라 relieved·hurt_bad 처럼 앞 턴·기분에 따라 갈리는 것은 정답이 넓다.
