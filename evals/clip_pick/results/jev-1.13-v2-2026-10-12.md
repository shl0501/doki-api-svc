# clip pick 평가 — jev-1.13

- 실행: 2026-10-12T16:20:36+09:00 · 공급자 `opencode` · 모델 `jev-1.13` · 프로토콜 `systemone` · reasoning_effort `None` · 동시성 4
- 응답 모델(served): ['jev-1.13']
- 케이스 100개 · 프롬프트/파싱/규칙은 운영 `clip_picker` 그대로

| 지표 | 값 |
|---|---|
| top1 정확 (최종 == best) | 77.0% (77/100) |
| top1 감정군 일치 (변형·good/bad 무시) | 79.0% (79/100) |
| top1 허용 (최종 ∈ acceptable) | 90.0% (90/100) |
| top1 허용 — 2.5초 제한 적용 | 90.0% (90/100) |
| top3 적중 (순위 3개 중 허용 있음) | 96.0% (96/100) |
| none 정밀도 | 100.0% (3/3) |
| none 재현율 | 21.4% (3/14) |
| 형식 오류 | 0 |
| 목록 밖 키로 무작위 폴백 | 0 |
| 호출 실패 | 0 |
| 지연 p50 | 0.58s |
| 지연 p90 | 0.90s |
| 지연 max | 1.35s |
| 2.5초 초과(실패 포함) | 0.0% (0/100) |

## 감정 vs none 혼동표

| 정답 \ 예측 | none | 감정 |
|---|---|---|
| none | 3 | 11 |
| 감정 | 0 | 86 |

## 허용 밖 선택

| id | 세트 | 유저 / 캐릭터 | 정답(best) | 선택 | 순위 | 지연 |
|---|---|---|---|---|---|---|
| v005 | 9-1 | 저 오늘 점심에 김치찌개 먹었어요 / 오 맛있었겠다. 저는 샌드위치로 대충 때웠어요. | none | **rapport_good** | rapport_good > pouty_good > pouty_bad | 0.60s |
| v029 | 10-1 | 저 지금 막 저녁 먹고 왔어요 / 아 드셨구나. 저는 이따 연습 끝나고 먹으려고요. | none | **rapport_good** | rapport_good > pouty_good > none | 0.54s |
| v042 | 10-2 | 응 나 지금 친구 만나러 가는 중 / 그래? 재밌게 놀다 와. | none | **encouraging_good** | encouraging_good > pouty_good > wistful_good | 0.53s |
| v049 | 10-3 | 나 지금 설거지하면서 통화 중이야 / 응 천천히 해. 물 튀지 않게 조심하고. | none | **worried_good** | worried_good > affection_good > tender_good | 0.56s |
| v055 | 11-1 | 지우 씨랑 통화하면 시간이 너무 빨리 가요 / 정말요? 저도 그래요… 아 이런 말 하니까 좀 쑥스럽네요. | shy_good | **sheepish_good** | sheepish_good > shy_good | 0.57s |
| v056 | 11-1 | 저 요즘 출근 시간이 좀 바뀌었어요. 여덟 시까지 가요 / 아 그럼 아침이 좀 바쁘시겠네요. | none | **sympathy_good** | sympathy_good > rapport_good > none | 0.54s |
| v067 | 11-3 | 나 내일 쉬는 날이야 / 그래? 그럼 오늘은 좀 늦게 자도 되겠네. | none | **tired_good** | tired_good > rapport_good > joy_good | 0.55s |
| v076 | 12-1 | 서린 씨 주사 놓을 때 무섭게 생겼을 것 같아요 / 어머 ㅋㅋ 저 주사 엄청 안 아프게 놓거든요? 맞아 보실래요? | playful_good | **expectant_good** | expectant_good > amused_good > playful_good | 0.64s |
| v093 | 12-3 | 나 내일 아침 일곱 시 비행기야 / 일곱 시? 그럼 다섯 시엔 일어나야겠네. 일찍 자. | none | **encouraging_good** | encouraging_good > worried_good > tired_good | 0.60s |
| v100 | 12-3 | 응 이따 봐 / 응, 이따 봐. | none | **wistful_good** | wistful_good > none | 0.56s |
