# 이어하기 통화의 호감도 게이지 · 웹 "처음부터 다시"

## 무엇을 바꿨나

- api-svc `GET /calls/{id}` 의 `session.affinity`(score·target·마지막 평가 턴)를 실었다 — 브랜치 `fix/call-resume-affinity`
- frontend 웹이 이어하기 재진입 때 그 값으로 게이지를 채우고, 스테이지 화면에 "처음부터 다시"를 붙였다 — 같은 이름 브랜치

## 왜

웹에서 스테이지 통화를 하다 나갔다 돌아오면 대화는 이어지는데(2026-09-22 이어하기 결정) 호감도
게이지만 0 으로 보였다. 서버 원장은 같은 run 이면 점수를 지우지 않는다. 재진입 응답에 호감도가
없어서 클라이언트가 다음 `assessment_ready` 가 올 때까지 빈 값으로 그렸을 뿐이다.

값은 chat-svc run 스냅샷의 `affinity` 블록을 그대로 투영한다. `member_character.affinity_score` 를
읽지 않은 이유: 목표 점수가 그 행에 없고(PASS 정산 때만 `affinity_stage_targets` 에 남는다), 칩
중계가 늦으면 스냅샷보다 뒤처질 수 있다. 스트림 칩도 같은 원장에서 나오므로 둘이 어긋나지 않는다.

"처음부터 다시"는 서버 변경 없이 기존 `POST /calls/{id}/abandon` 을 **기다린 뒤** 이야기 시트를
연다. 기다리지 않으면 다음 `start` 가 같은 판을 돌려줘 또 이어진다.

## 지금 진행 중인 것

- iOS·Android 는 손대지 않았다. 둘은 통화 화면에서 나가면 `abandon` 으로 판을 닫는다(iOS
  `leaveWithoutSettling`, Android `abandonCall`) — 이어하기가 웹에만 있다. 앱도 이어하기로 맞출지는
  사용자 결정 대기.

## 다음 세션이 알아야 할 것

- `session.affinity` 는 선택 필드다. 공략도 없는 판(FREE_CHAT)·chat-svc 가 블록을 못 실은 판·모양이
  어긋난 블록은 null 이고 전사는 그대로 나간다.
- 웹 게이지는 7번째 답부터 숨김 규칙(`affinityVisibility`)을 그대로 탄다 — 복원 값도 같은 규칙을 거친다.
- 되돌리기: 두 브랜치의 커밋을 revert. DB·마이그레이션 없음.
