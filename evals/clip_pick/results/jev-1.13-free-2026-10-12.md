# clip pick 평가 — jev-1.13-free

- 실행: 2026-10-12T15:47:56+09:00 · 공급자 `opencode` · 모델 `jev-1.13-free` · 프로토콜 `systemone` · reasoning_effort `None` · 동시성 4
- 응답 모델(served): ['jev-1.13-free']
- 케이스 68개 · 프롬프트/파싱/규칙은 운영 `clip_picker` 그대로

| 지표 | 값 |
|---|---|
| top1 정확 (최종 == best) | 73.5% (50/68) |
| top1 감정군 일치 (변형·good/bad 무시) | 76.5% (52/68) |
| top1 허용 (최종 ∈ acceptable) | 79.4% (54/68) |
| top1 허용 — 2.5초 제한 적용 | 79.4% (54/68) |
| top3 적중 (순위 3개 중 허용 있음) | 97.1% (66/68) |
| none 정밀도 | 100.0% (3/3) |
| none 재현율 | 18.8% (3/16) |
| 형식 오류 | 0 |
| 목록 밖 키로 무작위 폴백 | 0 |
| 호출 실패 | 0 |
| 지연 p50 | 0.53s |
| 지연 p90 | 0.84s |
| 지연 max | 1.02s |
| 2.5초 초과(실패 포함) | 0.0% (0/68) |

## 감정 vs none 혼동표

| 정답 \ 예측 | none | 감정 |
|---|---|---|
| none | 3 | 13 |
| 감정 | 0 | 52 |

## 허용 밖 선택

| id | 세트 | 유저 / 캐릭터 | 정답(best) | 선택 | 순위 | 지연 |
|---|---|---|---|---|---|---|
| c04 | 9-1 | 지금 퇴근하는 길이에요 / 네, 조심히 들어가세요. 저는 집에서 쉬고 있었어요. | none | **worried_good** | worried_good > worried_bad > none | 0.84s |
| c10 | 9-2 | 나 오늘 엘리베이터 문 닫히는 거 손으로 막으려다 그냥 끼었어 ㅋㅋ / 뭐야 그게 ㅋㅋㅋ 아 진짜 너답다. 안 다쳤지? | amused_good | **worried_good** | worried_good > amused_good > playful_good | 0.80s |
| c11 | 9-2 | 응 오늘은 그냥 집에서 빨래하고 청소했어 / 그랬구나. 나도 오늘은 별일 없이 보냈어. | none | **rapport_good** | rapport_good > none | 0.87s |
| c16 | 9-3 | 내일 아침 아홉 시에 회의 있어 / 응, 그럼 알람 맞춰 놓고 자. | none | **encouraging_good** | encouraging_good > none > tender_good | 0.87s |
| c26 | 10-2 | 응 나 지금 버스 탔어 / 오케이. 몇 정거장 가야 돼? | none | **curious_good** | curious_good > expectant_good > none | 0.54s |
| c34 | 10-3 | 오늘 저녁 뭐 먹을까 고민 중이야 / 음, 나는 아무거나 좋아. 네가 먹고 싶은 걸로 하자. | none | **expectant_good** | expectant_good > none > rapport_good | 0.49s |
| c38 | 11-1 | 저는 주로 주말에 운동해요 / 아 그렇군요. 저는 평일 저녁에 하는 편이에요. | none | **rapport_good** | rapport_good > none | 0.49s |
| c45 | 11-3 | 나 지금 샤워하고 나왔어 / 응, 머리 말리고 와. 기다릴게. | none | **expectant_good** | expectant_good > affection_good > none | 0.57s |
| c54 | 12-1 | 아 네 저는 회사가 강남이에요 / 아 강남이시구나. 저는 병원이 송파 쪽이에요. | none | **rapport_good** | rapport_good > none > surprised_good | 0.53s |
| c58 | 12-2 | 응 방금 집 도착했어 / 오 빨리 왔네. 씻고 좀 쉬어. | none | **worried_good** | worried_good > glad_good > tender_good | 0.48s |
| c65 | 9-1 | 네 지금 카페에 있어요 / 아 카페시구나. 저는 집이에요, 오늘은 좀 쉬려고요. | none | **rapport_good** | rapport_good > none > curious_good | 0.69s |
| c66 | 11-1 | 저 오늘 비 와서 우산 챙겼어요 / 잘하셨네요. 여기도 오후부터 온대요. | none | **admiring_good** | admiring_good > rapport_good > tender_good | 0.52s |
| c67 | 12-2 | 응 지금 밥 먹는 중이야 / 천천히 먹어. 다 먹으면 다시 얘기하자. | none | **affection_good** | affection_good > none > worried_good | 0.49s |
| c68 | 10-2 | 응 그 영화 봤어. 나쁘지 않더라 / 그래? 나도 시간 나면 봐야겠다. | none | **rapport_good** | rapport_good > curious_good > none | 1.02s |
