---
schema_version: "llmwiki-1.0"
id: "RAW-SERVICE-NAME-AI-PROCESSORS-20260929-001"
type: "raw"
title: "Service name Ping, and the AI processor disclosure rebuilt from vendors actually called"
description: "The service is named Ping while the company stays dokilabs; the privacy policy's AI processor list now comes from a declared list of vendors that actually receive user data, and terms v3 / privacy policy v2 were frozen with re-consent"
status: "archived"
source_layer: "raw"
event_type: "decision"
sensitivity: "normal"
synthesis_status: "ingested"
owners:
  - "TBD"
tags:
  - "legal"
  - "privacy"
  - "branding"
related_docs:
  - "../decisions/ADR-0027-legal-ai-processor-disclosure.md"
  - "../decisions/ADR-0026-app-settings-store.md"
verification: "corroborated"
created_at: "2026-09-29"
updated_at: "2026-09-29"
ingested_into:
  - "../decisions/ADR-0027-legal-ai-processor-disclosure.md"
---
# Service name Ping, and the AI processor disclosure rebuilt from vendors actually called

이 문서는 2026-09-29 하드코딩 설정값 전수조사에서 나온 사용자 결정과, 약관을 고치며 확인한 사실의 원문 근거다.

## Raw Input

사용자 결정은 다음과 같다.

- 서비스(앱) 이름은 Ping 이다. 회사명은 dokilabs(도키랩스)로 남는다. 약관에서도 회사와 서비스 이름을 나눈다.
- 웹 도메인은 앞으로 바뀔 수 있다. 문구에 박지 않는다.
- 사용자에게 보이는 서비스 이름은 환경 설정으로 둔다.
- 약관의 AI 처리업체 고지는 실제로 쓰는 업체를 조사한 뒤 명시한 목록으로 만든다.
- Langfuse 는 운영에서 켜져 있는지와 무관하게 고지에 넣는다.
- Gemini 는 세 서비스 모두 유료 프로젝트다.
- Fish Audio 는 운영에서 유료 버전을 쓴다.
- 약관은 새 버전까지 발행하고 전 회원에게 다시 동의를 받는다. 시행일은 2026-09-29 다.

조사로 확인한 사실은 다음과 같다.

- 예전 고지는 이 서비스의 호출 설정(`CHAT_LLM_PROVIDER`, `PLANNER_*`)에서 업체를 골랐다. 그 호출은 실행되지 않는 코드였다. 그래서 호출하지 않는 Grok 이 고지에 있었고, 실제로 데이터를 받는 Fish Audio 와 Langfuse 는 빠져 있었다.
- 이용자 데이터를 실제로 받는 곳은 넷이다. Gemini 는 chat-svc(대사·평가·추천 답변), api-svc(통화 클립 선택), voice-svc(음성 합성용 감정 분류)가 부른다. OpenAI 는 streaming-gateway(받아쓰기)와 api-svc(음성 회선이 없을 때의 음성 합성)가 부른다. Fish Audio 는 voice-svc 가 음성 합성에 쓴다. Langfuse 는 chat-svc 가 키가 있을 때 프롬프트와 출력을 보낸다.
- Fish Audio 의 운영 주체는 Hanabi AI Inc.(미국 델라웨어)다. 공개 이용약관(2024-08-18)은 등급을 가리지 않고 이용 데이터와 콘텐츠를 AI 모델 개발·학습·개선에 쓸 수 있다고 적는다. 같은 회사의 S2.1 Pro 무료 API 안내는 무료 모델의 요청이 모델 개선에 쓰일 수 있다고 하고, 유료 플랜은 데이터를 보관하지 않는다고 한다. 보관 기간을 숫자로 적은 문서는 찾지 못했다.
- voice-svc 의 배포 설정은 환경을 가리지 않고 무료 모델(`s2.1-pro-free`)을 가리킨다.
- Langfuse 의 운영 주체는 ClickHouse, Inc.(미국)다. 일본 리전은 도쿄의 AWS 시설이다. 개인정보처리방침은 계정 종료 뒤 한 달을 넘겨 보관하지 않는다고 적는다.

## Agent Notes

- `event_type` 은 decision 이다. 합성 대상은 ADR-0027 이다.
- Fish Audio 유료 플랜의 "보관하지 않음"은 그 회사의 제품 안내 글에 근거한다. 이용약관에는 유료 플랜 예외가 없다. 사용자에게 계약 조건에서 확인해 달라고 알렸다.
- 약관은 운영 기준(유료 Gemini, 유료 Fish Audio)으로 동결했다. 파일은 환경 공용이라 dev 에도 같은 문서가 게시된다. dev 가 무료 모델을 쓰는 동안 dev 에서는 고지와 실제가 다르다.
- 본문이 바뀌지 않은 문서 여섯 종은 버전과 시행일을 그대로 두었다. 동결 스크립트는 이미 동결된 문서를 그 문서의 시행일로 다시 렌더링해 비교하도록 고쳤다. 예전에는 모든 문서가 같은 날 게시된다고 가정해서 일부만 개정할 수 없었다.
- 로거 이름(`dokilabs.*`)과 약관 파일 형식 이름(`dokilabs-terms/1`)은 내부 식별자라 바꾸지 않았다.

## Required Follow-up

- **운영을 열기 전에** voice-svc 의 `FISH_AUDIO_MODEL` 을 유료 플랜의 모델로 바꾼다. 그러지 않으면 고지가 실제보다 좁다.
- Fish Audio 유료 플랜의 계약 조건에서 보관과 학습 이용 문구를 확인한다. 다르면 문구를 고쳐 새 버전을 낸다.
- 어느 서비스든 AI 업체를 더하거나 빼면 `LEGAL_AI_PROVIDERS` 를 고치고 약관을 개정한다. 이 목록은 다른 서비스의 설정을 읽지 못하므로 사람이 맞춰야 한다.
- 웹 주소가 정해지면 배포 env 에 `WEB_BASE_URL` 을 넣는다.
