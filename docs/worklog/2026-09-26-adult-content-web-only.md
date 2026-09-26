# 성인 콘텐츠 웹 전용 전환 (App Store 1.1.4 대응)

## 무엇을 바꿨나

- backend2: `X-Client-Platform` 헤더 축 추가 — 성인(ADULT) 등급은 **웹 + 인증 성인**
  둘 다 만족해야 나간다. 앱(iOS·AND)·헤더 없는 요청·심사 빌드는 무조건 차단(fail closed).
- 쇼츠·게시글에 항목 단위 `audience_rating` 컬럼(마이그레이션 098).
- `scripts/set_audience_flags.py` + 배포 잡 `audience-flags`:
  - 캐릭터 통째 ADULT: 박세라·한소민·정다은·서지안 (이름으로 매칭)
  - 항목 ADULT: gallery 98·83(이서연 탈의), 100(이하은 침대) / shorts 75(이서연), 86·79(이하은)
- frontend/WEB: 모든 API 경로(공통 client · SSE 스트림 · 게스트 세션)에
  `X-Client-Platform: web` 헤더. CORS allow_headers 에도 추가.

## 왜

Apple 이 1.1.4(노골적 성적 콘텐츠)로 리젝. 재제출 전략은 "앱은 클린, 성인
콘텐츠는 웹에서만"이다. 근거는 2026-09-26 전수 검수(155장, 검수 보드
frontend/docs/prototypes/preview-review-triage.html + 사용자 확정본).
캐릭터 자체가 선정적인 4명은 통째로, 나머지(이서연·이하은)는 문제 편만 가린다.

헤더는 위조 가능하지만 이 축은 보안 경계가 아니라 **스토어 정책 경계**다 —
미성년 차단은 여전히 본인인증(identity)이 맡는다.

## 지금 진행 중인 것

- dev 배포 대기: 마이그레이션 098 + audience-flags 잡이 함께 돈다.
- iOS 재제출 빌드(1.0(7))는 이 배포 이후에 아카이브해야 한다 — 심사원이 보는
  서버가 dev 스택이므로, 플래그가 반영된 뒤의 화면이 심사 대상이다.

## 다음 세션이 알아야 할 것

- **성인 콘텐츠 관련 목록 쿼리를 새로 만들면 `viewer_is_adult` 가 아니라
  `viewer_sees_adult` 를 써야 한다** — 전자는 플랫폼 축이 빠진다.
- 항목 단위 필터는 `item_audience_filter(모델.audience_rating, adult=...)` 를
  캐릭터 단위 `audience_filter` 와 **겹쳐** 걸어야 한다.
- 캐릭터 4명을 다시 공개(ALL)로 돌리려면 scripts/set_audience_flags.py 의
  목록을 고치는 게 아니라 **잡을 빼고** DB 를 직접 되돌린다 — 잡은 매 배포
  ADULT 로 다시 덮는다.
- lock_reason 에 `platform_restricted` 값이 추가됐다. 구버전 앱이 이 값을
  받으면 파싱은 되지만(문자열) 별도 안내 UI 는 없다.
