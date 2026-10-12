# 통화 감정 클립 선택기 평가 세트 — 2026-10-12

## 무엇을 바꿨나
`evals/clip_pick/` 에 케이스 68개·블라인드 정답(d002830), 운영 `pick_clip` 을 그대로 부르는
러너(2deb0d8), jev-1.13 / jev-1.13-free / gemini-3.5-flash-lite(참고) 결과와 README 를 넣었다.
운영 코드·설정은 바꾸지 않았다.

## 왜
선택기 모델을 바꿔 볼 때 운영 모델과 같은 잣대가 없었다. 정답을 모델 결과보다
먼저 커밋해 두어야 나중에 어느 모델을 돌려도 같은 기준이 된다.

- 러너는 프롬프트를 복사하지 않고 운영 `clip_picker` 를 import 한다. 운영 문구가 바뀌면
  평가도 함께 바뀐다(결과 파일의 날짜와 커밋을 같이 봐야 하는 이유).
- **jev 는 chat completions 를 받지 않는다**(OpenCode `400 ModelProtocolUnsupported`).
  TypeSafe System One 의 Choice 질문에 선택지별 확률로 답하는 분류 모델이다. 러너의
  `systemone` 어댑터가 운영 프롬프트를 실행 시점에 질문으로 옮긴다. 처음 실행에서 이걸
  몰라 68건이 전부 400 으로 거절됐다(완료 호출 아님) — 그래서 "성공 없이 3번 실패하면
  중단" 가드를 넣었다.
- OpenCode 의 gemini 도 chat completions 를 받지 않아 네이티브 `:generateContent` 로 부른다.
  운영 gemini 경로(Google OpenAI 호환)는 `--provider gemini` 가 운영과 같은 클라이언트로 부른다.

## 지금 진행 중인 것
- 운영 모델은 config 기본값(gemini-3.5-flash)이 아니라 env 가 덮어쓴 gpt-4.1-nano 다(dev·prod·local). OpenAI 키가 없어 돌리지 않았다. 러너에 `--provider openai` 를 넣었고 명령은 README 에 있다.
- jev 를 운영에 붙일지는 미정. 붙이려면 운영 클라이언트에 System One 변환이 필요하다.

## 다음 세션이 알아야 할 것
- `golden.jsonl` 은 모델 결과를 보고 고치지 않는다. 고칠 일이 생기면 새 버전 파일로 두고
  이전 결과와 섞어 비교하지 않는다.
- 결과: top1 허용 jev-1.13 80.9%, free 79.4%, flash-lite 77.9%. 세 모델 모두 평범한 말(none)을
  놓친다(재현율 19~25%). jev 의 none 확률 문턱(≥0.1)은 같은 세트로 고른 값이라 과적합이다.
- 러너는 `DEBUG=true`·`ALLOWED_HOSTS=` 를 기본값으로 넣고 Settings 를 만든다(테스트 conftest 와 같음).
- 키는 환경변수로만 읽는다. 결과 jsonl 에 키·헤더는 남지 않는다.

## 추가 — v2 세트(100개)와 jev-1.13 재평가

### 무엇을 바꿨나
`cases_v2.jsonl`·`golden_v2.jsonl`(80a4953, 모델 실행 전), 러너 `--cases/--golden/--only`(71ae824),
jev-1.13 v2 결과와 README v2 절(이 커밋).

### 왜
v1 정답은 평범한 말을 none 으로 엄격하게 넣어, 운영 프롬프트의 "가장 맞는 것 하나를 고른다,
none 은 예외" 의도와 달랐다. 의도에 맞춘 정답으로 다시 쟀다.

### 결과
jev-1.13 top1 허용 90/100, 감정 케이스 84/86, none 재현 3/14(정답 none 14개), p90 0.90초.
none 확률 ≥ 0.1 규칙(참고, 추가 호출 없음)이면 92/100.

### 다음 세션이 알아야 할 것
- `golden_v2.jsonl` 은 결과를 보고 고치지 않았다. 고칠 일이 생기면 v3 으로 새로 두고 섞지 않는다.
- 러너 기본값은 여전히 v1(68개)이다. v2 는 `--cases cases_v2.jsonl --golden golden_v2.jsonl`.
- 운영 모델 gpt-4.1-nano 는 이번에도 돌리지 않았다(키 없음·지시 범위 밖).
