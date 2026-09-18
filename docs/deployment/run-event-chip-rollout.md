# 칩 원장 반영 배포 순서 계약 (ASSESSMENT_READY)

chat-svc 가 발행하는 `ASSESSMENT_READY` RunEventV1 칩을 api-svc 가
`member_character` 원장에 반영한다. 발행자와 수신자의 배포 순서가 어긋나면
칩은 클레임 → 격리 → 재클레임을 영원히 반복한다. 이 순서는 계약이다.

## 순서

1. **api-svc 를 먼저 배포한다.** 파서가 `ASSESSMENT_READY`를 수용하고
   `apply_run_event`가 칩 분기를 가진 상태여야 한다. 이 배포는 기존
   `GENERATION_TERMINAL`·`RUN_STATE` 처리를 바꾸지 않으므로 chat-svc 가 아직
   발행하지 않는 동안에는 아무 일도 일어나지 않는다.
2. **그다음 chat-svc 발행을 켠다.** 발행이 켜지면 api-svc 는 클레임 즉시
   칩을 원장에 반영한다. 칩 이벤트는 발행 시점에 자체
   `generation_delivery` 예약을 받으므로 ACK 가 제 세대 수신확인 예약을
   건드리지 않는다.
3. **발행 on 이후 api-svc 롤백은 금지다.** 발행이 켜진 chat-svc 는 outbox 에
   쌓인 칩을 계속 클레임 가능 상태로 내어준다. 파서가 `ASSESSMENT_READY`를
   모르는 옛 api-svc 바이너리로 내려가면 그 칩들은 전송 오류로 클레임 배치를
   통째로 막고, 같은 세대의 지연 칩만 남는 단조 가드 뒤에서 재반영이
   불가능해진다. 롤백이 필요하면 먼저 chat-svc 발행을 끄고(내용은 SDD 원장
   경계 문서 참조) 대기열이 비는 것을 확인한 뒤에만 내린다.

## 수신 측 불변식

- receipt 기록과 원장 반영은 같은 트랜잭션이다. 크래시 창에서 둘 다 사라지고,
  재클레임이 절대 점수를 한 번 더 쓴다(증분 아님 — 이중 계상 없음).
- 같은 eventId 재클레임은 DUPLICATE 로 끝난다. 다른 eventId 로 온 같은
  `(runId, turnNo)` 재전송은 단조 가드가 버리고 ACK 로 마무리한다.
- 정수가 아닌 `affinity.score` 는 파서에서 통과시켜 해당 이벤트만 격리한다.
  클레임 루프 전체를 막지 않는다.
- 바인딩 전 칩은 `RUN_NOT_BOUND` 로 지연되고, 원장 행이 없는 쌍은
  `LEDGER_ROW_MISSING` 으로 격리된다.
