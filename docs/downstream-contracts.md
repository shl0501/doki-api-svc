# 하위 서비스 소비자 계약

api-svc 가 chat-svc·voice-svc 에 보내는 요청과 읽는 응답 칸의 정본은
`tests/contracts/downstream/<서비스>.json` 이다(ADR-0035 X3: 하위 서비스 엔드포인트마다 계약 테스트).
streaming-gateway 는 api-svc 가 부르지 않아 계약이 없다(통화 음성·받아쓰기는 voice-svc 와 앱이 게이트웨이와 직접 잇는다).

## 누가 무엇을 보나

| 자리 | 테스트 | 보는 것 |
|---|---|---|
| api-svc | `tests/contracts/test_downstream_contract_files.py` | 계약 파일 형식, 엔드포인트 id·경로 유일, 응답 예에 읽는 칸이 있음, `DIGEST` 가 파일과 같음 |
| api-svc | `tests/contracts/test_downstream_consumer.py` | 엔드포인트마다 실제 api-svc 함수를 가짜 전송으로 불러, 계약에 없는 경로·칸을 보내지 않고 필수 헤더를 싣는지, 계약 응답 예를 받아들이는지 |
| chat-svc | `tests/adapters/http/test_api_svc_consumer_contract.py` | 복사본 해시, 라우트 존재, 요청 예가 검증(422)·인증(401)에 걸리지 않음, 메모리 저장소로 낼 수 있는 응답(카탈로그·여정·세션·run·언어·포기)에 읽는 칸이 있음 |
| voice-svc | `server/tests/adapters/inbound/http/api-svc-consumer-contract.test.mjs` | 복사본 해시, 경로가 `paths.mjs` 와 같음, 저장소 SELECT 문의 칸으로 만든 행을 실제 라우트에 넣은 응답(배달 목록·Voice 목록)에 읽는 칸이 있음 |

## 계약을 바꿀 때

1. api-svc 에서 계약 JSON 과 그 엔드포인트를 부르는 코드·`test_downstream_consumer.py` 의 드라이버를 함께 고친다.
2. `python scripts/sync_downstream_contracts.py --chat-svc <chat-svc 체크아웃> --voice-svc <voice-svc 체크아웃>` 로 `DIGEST` 를 다시 쓰고 상대 레포 복사본을 옮긴다.
3. 상대 레포에도 PR 을 연다. 상대 레포의 계약 테스트가 통과해야 api-svc PR 을 병합한다 — 상대가 아직 내지 않는 칸을 읽기 시작하면 상대 레포 테스트가 먼저 실패한다.

상대 레포가 응답·라우트를 바꾸면 그 레포의 계약 테스트가 실패한다. 그때는 api-svc 계약과 코드를 먼저 바꾸고 위 순서를 따른다.
