# clip pick 평가 — gemini-3.5-flash-lite

- 실행: 2026-10-12T15:48:41+09:00 · 공급자 `opencode` · 모델 `gemini-3.5-flash-lite` · 프로토콜 `google` · reasoning_effort `none` · 동시성 4
- 응답 모델(served): ['gemini-3.5-flash-lite']
- 케이스 68개 · 프롬프트/파싱/규칙은 운영 `clip_picker` 그대로

| 지표 | 값 |
|---|---|
| top1 정확 (최종 == best) | 72.1% (49/68) |
| top1 감정군 일치 (변형·good/bad 무시) | 73.5% (50/68) |
| top1 허용 (최종 ∈ acceptable) | 77.9% (53/68) |
| top1 허용 — 2.5초 제한 적용 | 77.9% (53/68) |
| top3 적중 (순위 3개 중 허용 있음) | 82.4% (56/68) |
| none 정밀도 | 100.0% (4/4) |
| none 재현율 | 25.0% (4/16) |
| 형식 오류 | 10 |
| 목록 밖 키로 무작위 폴백 | 1 |
| 호출 실패 | 0 |
| 지연 p50 | 1.06s |
| 지연 p90 | 1.32s |
| 지연 max | 1.80s |
| 2.5초 초과(실패 포함) | 0.0% (0/68) |

## 감정 vs none 혼동표

| 정답 \ 예측 | none | 감정 |
|---|---|---|
| none | 4 | 12 |
| 감정 | 0 | 52 |

## 허용 밖 선택

| id | 세트 | 유저 / 캐릭터 | 정답(best) | 선택 | 순위 | 지연 |
|---|---|---|---|---|---|---|
| c01 | 9-1 | 저 오늘 최종 합격 연락 받았어요! / 와 진짜요?! 축하해요! 그동안 준비 엄청 하셨잖아요. | joy_good | **admiring_good** | admiring_good > joy_good > encouraging_good | 1.32s |
| c11 | 9-2 | 응 오늘은 그냥 집에서 빨래하고 청소했어 / 그랬구나. 나도 오늘은 별일 없이 보냈어. | none | **affection_good** | affection_good | 1.09s |
| c16 | 9-3 | 내일 아침 아홉 시에 회의 있어 / 응, 그럼 알람 맞춰 놓고 자. | none | **encouraging_good** | encouraging_good > worried_good | 1.17s |
| c20 | 10-1 | 오늘 경기 몇 시에 끝나요? / 아홉 시쯤 끝날 거예요. 정리하고 나오면 열 시 정도? | none | **expectant_good** | expectant_good | 1.33s |
| c26 | 10-2 | 응 나 지금 버스 탔어 / 오케이. 몇 정거장 가야 돼? | none | **curious_good** | curious_good > expectant_good | 1.14s |
| c34 | 10-3 | 오늘 저녁 뭐 먹을까 고민 중이야 / 음, 나는 아무거나 좋아. 네가 먹고 싶은 걸로 하자. | none | **expectant_good** | expectant_good > tender_good | 1.04s |
| c44 | 11-3 | 할머니가 오늘 입원하셨어. 많이 안 좋으시대 / 아… 그랬구나. 마음 많이 무겁겠다. 할머니 얼른 나으셨으면 좋겠어. | sad_good | **sympathy_bad** | sympathy_bad > sad_bad > sympathy_good | 1.05s |
| c45 | 11-3 | 나 지금 샤워하고 나왔어 / 응, 머리 말리고 와. 기다릴게. | none | **expectant_good** | expectant_good > tender_good | 1.07s |
| c54 | 12-1 | 아 네 저는 회사가 강남이에요 / 아 강남이시구나. 저는 병원이 송파 쪽이에요. | none | **rapport_good** | rapport_good | 1.04s |
| c58 | 12-2 | 응 방금 집 도착했어 / 오 빨리 왔네. 씻고 좀 쉬어. | none | **tender_good** | tender_good | 0.99s |
| c61 | 12-3 | 나 내일 오후에 장 보러 갈 거야 / 응, 우유 떨어졌다고 했지? 그것도 사. | none | **expectant_good** | expectant_good > tender_good | 1.45s |
| c63 | 12-3 | 미안 늦었지? 기다렸어? / 괜찮아 괜찮아, 나도 방금 왔어. 오느라 고생했어. | tender_good | **relieved_good** | relieved_good > tender_good | 0.87s |
| c66 | 11-1 | 저 오늘 비 와서 우산 챙겼어요 / 잘하셨네요. 여기도 오후부터 온대요. | none | **worried_good** | worried_good | 0.90s |
| c67 | 12-2 | 응 지금 밥 먹는 중이야 / 천천히 먹어. 다 먹으면 다시 얘기하자. | none | **tender_good** | tender_good | 1.25s |
| c68 | 10-2 | 응 그 영화 봤어. 나쁘지 않더라 / 그래? 나도 시간 나면 봐야겠다. | none | **expectant_good** | expectant_good | 1.18s |
