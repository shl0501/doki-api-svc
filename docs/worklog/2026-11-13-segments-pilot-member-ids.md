# 2026-11-13 `content.segments` 에 `pilot_member_ids` — 파일럿 테스터 전용 노출

## 무엇을 바꿨나

`content.segments` 에 `pilot_member_ids`(회원 id 목록)와 노출 값 `pilot` 을 더했다. `pilot` 으로 적은 캐릭터·쇼츠는
파일럿 회원과 미리보기 회원에게만 목록·탐색·검색·피드에 오른다.
커밋은 이 문서와 같은 커밋(브랜치 `feat/content-pilot-members`).

## 왜

`preview_member_ids` 는 감춘 음지 콘텐츠까지 모두 여는 명단이라, 공장에서 만든 시연 캐릭터(손흥민 등)를
보여 줄 계정을 거기에 넣을 수 없다(팀 결정, 2026-11-13). 파일럿 회원은 `pilot` 콘텐츠만 더 보고,
`preview` 콘텐츠는 못 보며, 신규·기존 구분은 가입 시각대로 따른다.

## 지금 진행 중인 것

- **이 코드가 배포되기 전에 `pilot_member_ids` 나 `pilot` 값을 넣으면 모르는 키·값이라 캐릭터 목록·쇼츠 피드가
  실패한다**(ADR-0026). 배포 뒤에 넣는다.
- backoffice factory-import 의 `content.segments` 검사도 같은 키를 알아야 한다(따로 고친다).

## 다음 세션이 알아야 할 것

- `preview_member_ids` 가 먼저다 — 두 목록에 다 있으면 모든 것을 본다.
- 되돌리기: 값에서 `pilot` 항목과 `pilot_member_ids` 를 먼저 빼고 코드를 되돌린다.
