# 2026-10-21 안드로이드 본인인증 잠금 콘텐츠 · 모든 캐릭터 노출 (api-svc + frontend)

## 무엇을 바꿨나

안드로이드에 성인 등급 캐릭터·숏츠·게시글을 본인인증 잠금으로 싣고, 인증 성인에게 연다. 켜지 않은 캐릭터도
웹처럼 안드로이드에 띄운다. api-svc `feat/android-adult-characters`(`d1d318c`, PR #188) · frontend Android
`feat/android-adult-characters`(`4023c64`).

## 왜

대표 지시. 심사 회피 토글이 아니다 — 심사 빌드에도 그대로 보이고 스위치는 공개 시점만 정한다. 화면에는 나이
숫자·"성인" 문구 없이 자물쇠와 "본인인증을 하면 만날/볼 수 있어요" 만 쓴다. iOS 는 지금처럼 숨기고 웹은 그대로.

## 지금 진행 중인 것

- 배포·DB 적용 안 함. migration `149_android_content_switches` 가 키 셋을 넣는다:
  `android.adult_content_enabled=false`, `android.all_characters_enabled=true`(배포 즉시 적용), `android.identity_verification=false`.
- 실기기 확인 안 함(앱 실행은 사용자가 한다).

## 다음 세션이 알아야 할 것

- 켜는 순서: 서버 배포 → 이 안드로이드 빌드 배포·보급 → `android.identity_verification=true` → `android.adult_content_enabled=true`.
  옛 안드로이드 빌드는 `locked` 를 몰라 잠긴 카드를 보통 카드로 그린다(누르면 403·실패 안내). 그래서 성인 스위치는 새 빌드가 퍼진 뒤에 켠다.
- 이 빌드부터 안드로이드는 `app.identity_verification` 을 보지 않는다. 지금 그 키로 안드로이드 본인인증을 켜 두었다면
  `android.identity_verification` 도 함께 켜야 한다.
- 되돌리기: 값을 "false" 로(서버 캐시 30초). 서버 판정은 `content_access.adult_platform`·`availability.client_lists_all_characters` 두 곳.
- 남은 웹/안드로이드 차이(이번에 안 바꿈): 웹 전체 숏츠 피드의 유료 편 섞기 순서, 게시글 "너에게만"(웹은 구매 하나, 앱은 여자친구 단계+구매), 웹 하루 무료 한도.
