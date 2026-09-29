---
schema_version: "llmwiki-1.0"
id: "RAW-APP-SETTINGS-STORE-20260929-001"
type: "raw"
title: "Hardcoded settings audit and the split between environment and database settings"
description: "User decisions from the 2026-09-29 hardcoding audit: fail-closed DEBUG, app_config as the policy store with public flag and no code defaults, and which values move where"
status: "archived"
source_layer: "raw"
event_type: "decision"
sensitivity: "normal"
synthesis_status: "ingested"
owners:
  - "TBD"
tags:
  - "config"
  - "app-config"
  - "settings"
related_docs:
  - "../decisions/ADR-0026-app-settings-store.md"
verification: "corroborated"
created_at: "2026-09-29"
updated_at: "2026-09-29"
ingested_into:
  - "../decisions/ADR-0026-app-settings-store.md"
  - "../decisions/ADR-0022-credit-commerce.md"
  - "../domains/credit-commerce.md"
---
# Hardcoded settings audit and the split between environment and database settings

이 문서는 2026-09-29 하드코딩 설정값 전수조사와 그 뒤 항목별 협의에서 사용자가 내린 결정의 원문 근거다.

## Raw Input

사용자 요청은 코드에 박힌 값 가운데 앱 설정으로 다뤄야 할 것을 전수조사하고, 설정을 DB 로 관리할 것과 환경변수로 관리할 것 두 종류로 나누라는 것이었다. 조사 뒤 사용자는 구현에 앞서 모든 항목을 협의하라고 지시했고, 아래를 직접 골랐다.

- `DEBUG` 기본값은 false 로 뒤집는다. 역할별 스위치로 쪼개지는 않는다.
- DB 설정 저장소는 새 표를 만들지 않고 기존 `app_config` 를 확장한다.
- `GET /api/v1/app/config` 의 공개 범위는 행마다 두는 `is_public` 컬럼으로 정하고 기본은 비공개다.
- DB 설정은 프로세스 메모리에 짧게 담아 읽는다. 돈이 움직이는 값은 트랜잭션 안에서 직접 읽는다.
- 행이 없을 때는 가격뿐 아니라 **모든 키가 실패**한다. 코드 기본값을 두지 않는다.
- 게스트 통화·쇼츠 한도는 DB 공개 키로 옮긴다. 쇼츠 한도의 서버 강제는 추가하지 않는다.
- 스테이지 최소 클립 수는 DB 전역 값으로 옮긴다.
- 특별행동 가격의 코드 폴백은 없애고, 행이 없으면 구매를 거절한다.
- 사진 쿨다운·감출 캐릭터·보너스 크레딧 만료일은 환경변수에서 DB 로 옮긴다.
- 결제 자가 취소에 기간을 둔다. 승인 시각부터 7일이고 약관의 청약철회 기간과 같다.
- 메시지 길이 제한, 행위별 필요 약관 매핑, 스테이지 해금 규칙은 코드에 둔다.
- 체크아웃 데모 스위치와 성인인증 게이트는 환경변수로 남긴다.
- 서비스 이름은 Ping 이고 회사명 dokilabs 와 구분한다. 토큰 발급자는 앱 이름에서 분리해 `ping` 으로 한다. 배포 순간 access 토큰이 전부 무효가 되는 것을 받아들인다.
- refresh 토큰 수명은 환경변수로 뺀다. 게스트용 수명을 따로 두지는 않는다.
- Apple 대상은 목록으로 받고, 카카오 `redirect_uri` 는 허용 목록과 대조하며, 소셜 로그인 시계 오차는 Apple·Google 을 한 값으로 맞춘다.
- S3·SES 호출 상한, HTTP 풀 크기, 통화 클립 캐시 시간, 결제 준비 주문 수명과 worker backoff, 추천 발화 동시 처리 수, 내부 용량 조회 열쇠, HSTS, uvicorn 프록시 설정을 환경변수로 뺀다.
- TTS 입력 길이, STT 업로드 크기, 관측 파라미터, OAuth HTTP 타임아웃은 코드에 둔다.

조사 중 확인한 사실은 다음과 같다.

- `GET /api/v1/app/config` 는 인증 없이 `app_config` 표 전체를 반환하고 있었다. 파일 첫머리 주석은 공개 키만 반환한다고 적혀 있어 코드와 달랐다.
- `get_settings()` 는 프로세스 수명 동안 캐시된다. 환경변수로는 재기동 없이 값을 바꿀 수 없다.
- 감출 캐릭터 목록은 `character.is_active` 와 효과가 다르다. 감춤은 목록·탐색에서만 빼고 상세 조회와 통화는 막지 않는다.
- 탐색 피드는 `is_active` 를 확인하지 않아 내린 캐릭터도 탐색 영상이 있으면 나올 수 있었다. 사용자는 함께 고치라고 했다.

## Agent Notes

- `event_type` 은 decision 이다. 합성 대상은 ADR-0026 이다.
- 환경변수였던 세 값은 배포 env 가 코드 기본값과 다른 값을 넣어 두었을 수 있다. 그래서 migration 099 는 실행 시점의 환경변수를 먼저 읽어 옮기고, 없을 때만 예전 코드 기본값을 넣는다. 이 판단은 agent 가 내렸고 사용자에게 보고했다.
- 같은 협의에서 나온 다른 결정(서비스 이름 분리, 약관 AI 처리업체 고지, 죽은 로컬 LLM 경로 제거)은 각 작업의 raw 로 따로 남긴다.

- 추천 발화 동시 처리 수는 사용자가 fleet 예산에도 넣으라고 했으나 넣지 않았다. fleet manifest 의 필드가 늘면 이미 쓰이는 manifest 와 chat-svc 용량 측정 스크립트가 만드는 manifest 가 부팅 검증에서 거절된다. 환경변수로만 빼고 이 차이를 사용자에게 보고했다.
- 업스트림 스트림의 유휴 읽기 상한은 기본값을 비워 두었다. chat-svc 는 이벤트 루프에서 10초마다 keepalive 를 보내지만, 모든 구간에서 끊기지 않는지 확인하지 못했다.

## Required Follow-up

- 배포 env 에서 `PHOTO_COOLDOWN_TURNS`, `HIDDEN_CHARACTER_IDS`, `CREDIT_BONUS_EXPIRE_DAYS` 를 지우는 것은 migration 099 가 돈 뒤여야 한다.
- 앱은 게스트 한도를 아직 자체 상수로 갖고 있다. `GET /api/v1/app/config` 의 `guest.call_limit`, `guest.shorts_limit` 을 읽도록 바꾸는 일은 클라이언트 후속이다.
- 자가 취소 기간이 지난 결제의 안내 문구를 앱이 `SELF_CANCEL_WINDOW_EXPIRED` 코드로 처리하는지 확인한다.
