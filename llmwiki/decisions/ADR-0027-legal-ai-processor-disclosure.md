---
schema_version: "llmwiki-1.0"
id: "ADR-0027"
type: "decision"
title: "Service Name Separation and Declared AI Processor Disclosure"
description: "Legal documents name the service (Ping) separately from the company, and the privacy policy's AI processor list is rendered from a declared list of vendors that actually receive user data, not from this service's own call settings"
status: "draft"
owners:
  - "TBD"
tags:
  - "legal"
  - "privacy"
  - "branding"
applies_to:
  - "app/legal/documents_v2.py"
  - "app/legal/documents_en.py"
  - "app/legal/documents_ja.py"
  - "scripts/publish_legal_v2.py"
  - "app/config.py"
  - "data/seed/terms"
source_refs:
  - kind: "raw"
    path: "llmwiki/raw/2026-09-29-service-name-and-ai-processor-disclosure.md"
  - kind: "test"
    path: "tests/test_legal_documents.py"
related_docs:
  - "ADR-0026-app-settings-store.md"
  - "ADR-0020-conversation-progression-ownership.md"
  - "../raw/2026-09-29-service-name-and-ai-processor-disclosure.md"
verification: "corroborated"
created_at: "2026-09-29"
updated_at: "2026-09-29"
---
# Context

서비스의 이름은 Ping 이고 회사의 이름은 dokilabs(도키랩스)다. 약관과 사용자에게 보이는 문구는 둘을 구분하지 않고 서비스 자리에 `dokilabs` 를 적고 있었다.

개인정보처리방침은 이용자의 대화와 음성이 넘어가는 외부 AI 처리업체를 적어야 한다. 예전 생성기는 그 목록을 이 서비스의 호출 설정에서 골랐다. 대사 생성이 chat-svc 로 옮겨 간 뒤 그 설정은 호출을 만들지 않았고, 실제 호출은 다른 서비스들이 했다. 그 결과 호출하지 않는 업체가 고지에 있었고 실제로 데이터를 받는 업체가 빠져 있었다.

# Decision

## 이름

- 서비스 이름은 `SERVICE_DISPLAY_NAME`(기본 `Ping`)이다. 회사 이름은 `LEGAL_COMPANY_NAME` 이다. 약관은 "회사가 제공하는 서비스"의 꼴로 둘을 함께 적는다.
- 결제 메일, 체크아웃 페이지, 받아쓰기 프롬프트도 서비스 이름을 설정에서 읽는다.
- 웹 주소는 `WEB_BASE_URL` 이다. 비어 있으면 안내 문구는 주소 없이 "웹"이라고만 적는다.
- 로거 이름과 약관 파일 형식 이름 같은 내부 식별자는 바꾸지 않는다.

## AI 처리업체 목록

- 목록은 `LEGAL_AI_PROVIDERS` 가 정한다. 쓸 수 있는 이름은 `gemini`, `openai`, `fish`, `langfuse`, `grok`, `solar` 이고 모르는 이름은 부팅에서 거절한다.
- **이 서비스의 호출 설정에서 유도하지 않는다.** 대사·음성·받아쓰기는 다른 서비스가 만든다. 목록은 제품 전체에서 이용자 데이터를 받는 업체를 사람이 확인해 적는다.
- 업체별 문구(운영 주체, 나라, 넘어가는 항목, 목적, 보관 조건, 문의처)는 `app/legal` 이 언어마다 갖는다.
- 데이터 이용 조건이 등급에 따라 갈리는 업체는 등급을 설정으로 밝힌다. `GEMINI_DATA_USE_MODE` 와 `FISH_DATA_USE_MODE` 가 그렇다. 운영 약관은 둘 다 `paid` 일 때만 동결할 수 있다.

## 지금의 목록

| 이름 | 운영 주체 | 부르는 서비스 | 넘어가는 것 |
|---|---|---|---|
| `gemini` | Google LLC | chat-svc, api-svc, voice-svc | 대화 입력·문맥·AI 응답 |
| `openai` | OpenAI, L.L.C. | streaming-gateway, api-svc | 마이크 음성, AI 응답 문장 |
| `fish` | Hanabi AI Inc. | voice-svc | AI 응답 문장 |
| `langfuse` | ClickHouse, Inc. | chat-svc | 대화 입력·문맥·AI 응답 |

Langfuse 는 운영에서 켜져 있는지와 무관하게 적는다. 켤 수 있는 경로가 있으면 고지가 실제보다 넓은 쪽이 안전하다.

## 버전과 재동의

- 이용약관은 v3, 개인정보처리방침은 v2 다. 한국어·영어·일본어 모두 같다.
- 두 문서의 묶음 동의 버전은 3 이다. 이용약관이 필수 문서라 전 회원이 다시 동의한다.
- 본문이 바뀌지 않은 문서 여섯 종은 버전, 동의 버전, 시행일을 그대로 둔다.
- 동의 버전은 문서마다 갖는다. 예전에는 게시 스크립트의 상수 하나였고, 일부만 개정하면 나머지 문서가 동결된 파일과 달라져 게시가 막혔다.

# Storage and Rollout

약관은 `data/seed/terms/` 의 파일로 동결되고 배포의 seed 잡이 DB 에 넣는다. **파일을 커밋하는 것이 사실상 발행이다.** 시행일이 지난 문서는 배포 즉시 노출된다.

동결 스크립트는 이미 동결된 문서를 그 문서의 시행일로 다시 렌더링해 비교한다. 요청한 시행일은 새로 쓰는 문서에만 붙는다.

동결된 약관은 Fish Audio 유료 플랜(요청 내용을 보관하지 않음)을 전제로 한다. voice-svc 의 모델은 환경마다 다르다. `.env` 레포의 `prod/voice-svc/.env` 는 유료 모델 `s2.1-pro` 를, `dev/voice-svc/.env` 는 무료 모델 `s2.1-pro-free` 를 준다. 예전에는 voice-svc 의 `deploy/roles.yaml` 이 환경을 가리지 않고 무료 모델을 고정했고, 2026-09-29 에 그 값을 뺐다. 약관 파일은 환경 공용이라 dev 에도 같은 문서가 게시되므로, dev 에서는 고지와 실제가 다르다.

> ⚠️ Contradiction: 유료 플랜의 "요청 내용을 보관하지 않음"은 Fish Audio 의 제품 안내 글에 근거한다.
> 같은 회사의 이용약관(2024-08-18)은 등급을 가리지 않고 이용 데이터와 콘텐츠를 AI 모델 개발·학습·
> 개선에 쓸 수 있다고 적는다. 유료 플랜의 계약 조건에서 보관과 학습 이용 문구를 확인해야 하고,
> 확인한 뒤 이 표시를 지우거나 약관 문구를 고쳐 새 버전을 낸다.

# Change Guidance

- 어느 서비스든 AI 업체를 더하거나 빼거나 등급을 바꾸면 `LEGAL_AI_PROVIDERS` 와 등급 설정을 고치고 개인정보처리방침의 버전을 올린다. 이 서비스는 다른 서비스의 설정을 읽지 못한다.
- 새 업체는 `LEGAL_AI_PROVIDER_NAMES` 에 이름을 더하고 세 언어의 문구를 함께 쓴다.
- 보관 기간이나 학습 이용 여부는 업체의 계약이나 공개 문서에서 확인한 것만 적는다. 확인하지 못한 것을 지어내지 않는다.
- 동결된 파일은 고치지 않는다. 본문을 바꾸려면 버전을 올린다.
- 필수 문서의 동의 버전을 올리면 전 회원에게 재동의 화면이 뜬다.

# Verification

세 언어의 문서가 서비스 이름을 담고 회사명과 구분하는지, 처리업체 목록이 선언한 목록만 따르는지, 호출하지 않는 업체가 없는지를 테스트로 본다. 무료 등급으로는 동결할 수 없는지, 일부만 개정할 때 나머지 문서가 예전 시행일로 남는지, 바뀐 본문은 여전히 거절되는지도 본다.
