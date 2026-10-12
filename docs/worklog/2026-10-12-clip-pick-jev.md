# 2026-10-12 통화 클립 선택을 jev 로 돌릴 수 있게 한다

## 무엇을 바꿨나

`CLIP_PICK_LLM_PROVIDER=opencode` 를 추가했다. 이 값이면 통화 후속 영상 선택이
OpenCode `/systemone` 으로 jev(`jev-1.13`)를 부른다. 다른 공급자의 동작은 그대로다.

- `app/config.py` — `ClipPickLLMProvider`(opencode 포함), `OPENCODE_API_KEY`·`OPENCODE_MODEL`·
  `OPENCODE_BASE_URL`, `CLIP_PICK_MIN_PROB`(기본 0.05)
- `app/services/character_chat/llm/client.py` — `SystemOneChoiceClient`
- `app/services/character/clip_picker.py` — jev 일 때 같은 지침·후보 설명을 선택지로 보내고,
  확률 순 상위 3개를 기존 규칙(`_apply_rules`)에 넘긴다
- `tests/test_clip_pick_jev.py`

## 왜

- 평가(api-svc PR #121, `evals/clip_pick`)에서 대화 100건 중 90건이 받아들일 만한 몸짓,
  감정이 있는 대화 84/86, 지연 p90 0.90초였다. 프론티어 모델(Opus) 판단과 거의 같다.
- jev 는 글을 쓰지 않아 chat completions 로 못 부른다(OpenCode 400
  `ModelProtocolUnsupported`). 그래서 클라이언트를 따로 둔다.
- 프롬프트 문장을 복사하지 않으려고 지침(`_instruction_lines`)과 후보 설명(`_describe`)을
  글 모델 프롬프트와 함께 쓰게 나눴다. 평가 때 보낸 질문과 같은 문장이다.

## 지금 진행 중인 것

- 코드만 넣었다. **dev/prod 의 env 는 아직 gpt-4.1-nano 다.** 바꾸려면 env 레포의 api-svc
  .env 에 아래를 넣고 재배포한다.

  ```
  CLIP_PICK_LLM_PROVIDER=opencode
  CLIP_PICK_LLM_MODEL=jev-1.13
  OPENCODE_API_KEY=<키>
  ```

- 약관의 AI 처리업체 목록(`LEGAL_AI_PROVIDERS`)에 OpenCode 가 없다. 운영에 켜기 전에
  고지 여부를 정해야 한다.

## 다음 세션이 알아야 할 것

- 되돌리기: env 를 `CLIP_PICK_LLM_PROVIDER=openai`, `CLIP_PICK_LLM_MODEL=gpt-4.1-nano` 로
  돌리고 재배포. 코드는 그대로 둬도 된다.
- 첫 호출은 TLS 연결 때문에 1.5초 안팎이다(한국 → OpenCode 댈러스). 연결을 이어 쓰므로
  그 뒤는 0.5~0.7초. 제한 2.5초 안이다.
- jev 일 때 `CLIP_PICK_JUDGMENT`·`CLIP_PICK_REASONING_EFFORT` 는 쓰이지 않는다. 로그의
  `후보순위=` 에 점수 대신 확률이 찍힌다.
- 약점: 평범한 말에도 가벼운 몸짓(맞장구·공감)을 붙이는 편이다(가만히 정답 14건 중 3건만
  none).
