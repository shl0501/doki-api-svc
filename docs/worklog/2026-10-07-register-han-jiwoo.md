# Han Jiwoo Registration — 2026-10-07

## Character

- 이름: 한지우 (`han-jiwoo`), 26세, 170cm, ENFJ, 헬스장 인포 알바.
- 사용자 역할: 운동이라는 걸 좀 해 볼까 싶어 동네 헬스장에 처음 등록한 성인 회원.
- 훅: 운동을 시작한 이유와, 계속 오게 된 이유가 달라졌다.
- 등록할 때 생긋생긋 웃어 주고, 운동하는 동안에도 자꾸 눈이 마주친다. 친절인지 호감인지 헷갈리던 중, 지우가 스트레칭을 알려 주겠다며 먼저 다가온다. 마감 후 불이 꺼지고 퇴근하려는 지우를 내가 먼저 불러 헬스장 안쪽 운동 벤치에 잠깐 앉힌다. 지우가 왜 불렀는지 묻는 말로 대화를 시작한다.
- 사용자가 트레이너 설정을 인포 직원(알바)로 정정했다. 이름·나이·키·MBTI와 UID는 유지하며 직업·소개·TMI·단계 목표·이야기·사진 브리프를 함께 수정했다. 이어서 사용자 요청에 따라 2단계는 간단한 스트레칭을 함께하는 장면, 3단계는 불 꺼진 헬스장에서 퇴근하는 지우에게 내가 먼저 말 거는 장면으로 정정했다. 전문 PT 담당 설정은 없으며, 인포 알바가 본인이 평소 하던 가벼운 스트레칭을 보여 주는 상황이다.

## Backend Registration

`126_register_han_jiwoo`는 109·116과 같은 api-svc 등록 경로를 사용한다. 기존 시드가 있는 DB에 캐릭터와 MISSION 3단계를 발급한다. 같은 handle은 건너뛰며 기존 행을 덮지 않는다. 빈 DB는 시드 숫자 ID 충돌 방지를 위해 건너뛴다. 이후 seed snapshot 갱신이 필요한 기존 계약이다.

`data/character_profile_cards.json`에는 한국어 프로필과 관계 단계 0~3의 TMI 4개를 추가했다. 영어·일본어 콘텐츠는 한국어로 폴백한다. `data/approved_stage_stories.json`에는 도입 화면·독백·두 갈래 선택·실제 장소 도착까지 3단계를 추가했다. 세 단계 모두 현장에서 만나는 흐름이며 사전에 원격 메시지를 주고받지 않는다. 연락처 교환을 도착 전 확정하지 않는다.

- `characterUid`: `0b77d66e-d4d6-57ac-8a63-fa9657e93f7e`
- `stage 1 UID`: `849920d8-0d29-5c4b-9a5c-243b12ea8d25`
- `stage 2 UID`: `4f19c766-5adf-5184-ab26-4ec39cb0741e`
- `stage 3 UID`: `2e6b437d-2a8f-588f-9305-bf6900def489`

## Stage and Photo Brief

이미지는 아직 없으므로 `photos_pending: true`다. 각 단계의 사진은 아래 세 시점에 제작한다. 준비되면 PHOTO 패널을 기존 글 사이에 추가한다. 회원과 밖에서 만나면 안 된다는 대사는 이 가상 헬스장의 내부 규칙 설정이다.

### Stage 1: 운동이나 해 볼까 했는데

장소: 헬스장 인포 데스크.

- 도입 직후: 인포 데스크에서 처음 고개를 들고 웃는 지우, 이름표와 등록 안내서가 보이는 첫인상.
- 선택지 전: 등록 안내서를 짚다가 내 얼굴을 보며 생긋 웃는 지우의 상반신.
- 도착 직전: 흰 티셔츠·STAFF 이름표 차림으로 데스크 너머에서 턱을 괴고 눈을 맞추는 지우. 사용자가 준 1단계 대표 사진과 같은 복장·자세·구도로 영상이 시작한다.

### Stage 2: 스트레칭, 알려드릴까요?

장소: 헬스장 스트레칭 존.

- 도입 직후: 스트레칭 존에 앉은 내 쪽으로 매트를 들고 다가오는 보라색 긴팔 운동복 차림 지우.
- 선택지 전: 보라색 긴팔 운동복 차림으로 옆자리 매트를 펴다 고개를 들고 눈을 맞추는 지우.
- 도착 직전: 스트레칭 존 매트에 앉아 무릎에 팔을 얹고 턱을 괸 지우. 보라색 긴팔·검은 운동 하의·올려 묶은 머리, 사용자가 준 2단계 대표 사진과 같은 복장·자세·구도로 영상이 시작한다.

### Stage 3: 퇴근하기 전에, 잠깐만요

장소: 마감한 헬스장 헬스장 안쪽 운동 벤치.

- 도입 직후: 운동 구역 불이 꺼지고, 지우가 마감 정리를 마친 뒤 가방을 들고 퇴근하려는 모습.
- 선택지 전: 내가 이름을 부르자 흰 집업 차림의 지우가 돌아보고 벤치 쪽으로 다가오는 순간.
- 도착 직전: 마감 조명이 남은 실내 운동 벤치에 앉아 가방·물병·수건을 옆에 두고 한 손으로 턱을 괸 지우. 흰 집업·검은 운동 하의·느슨하게 올려 묶은 머리, 사용자가 준 3단계 사진과 같은 자리·복장·구도로 영상이 시작한다.
- 촬영·대화 오프닝: “왜 불렀어요? 할 말 있어요?” 살짝 웃으며 이유가 궁금하다는 듯 묻는다.
- 내가 먼저 불러 잠깐 앉아 달라고 제안한다. 지우가 다가와 앉은 뒤 오프닝으로 이어진다. 첫 장소는 걷는 길이나 편의점이 아니다.
- `presentation.ending_line`과 ARRIVAL에 오프닝을 기록한다. 이는 제작·미리보기 기준이며 실제 chat-svc의 첫 음성 대사는 backoffice 저작/발행이 필요하다.

## Release State

`is_active=false`, `call_enabled=false`, `chat_enabled=false`, 음성 묶음 없음. 사진·단계별 통화 영상·실제 음성 묶음과 backoffice의 chat-svc 저작/검수/발행이 준비돼야 사용자에게 활성화한다. 영상은 통화 UI로 재생되더라도 실제 같은 장소에서 만난 장면을 이어 간다.

현재 로컬 공유 API DB는 070이고 최신 코드 head는 124다. 공유 DB 전체를 새 마이그레이션으로 올리는 작업은 이 캐릭터 등록 요청에 섞지 않는다. 별도 PostgreSQL 테스트 DB에서 마이그레이션·스토리·카드를 검증한다. 운영 배포/공유 DB 반영과 독립적인 검증이다.

## Ownership Caveat

`docs/character-onboarding.md`의 backoffice 슬롯 발급 설명과 ADR-0029/109/116의 api-svc migration 등록 경로는 서로 다르다. 이번 작업은 기존 캐릭터 등록 코드와 ADR-0029를 따른다. chat-svc에는 여기 발급된 UID만 전달하고, 이 작업을 chat-svc 콘텐츠 발행 완료로 보고하지 않는다.

## Verification

- `tests/test_character_profile_card.py`와 `tests/test_interactive_stage_stories.py`: 24개 통과.
- `tests/migrations/test_han_jiwoo_registration.py`: 실제 PostgreSQL의 disposable DB에서 2개 통과. 빈 DB 건너뛰기, 기존 행 보존, UID 일치, 비활성 등록, downgrade 후 재적용과 카드·패널 재적재를 확인했다.
- 한국어 프로필 폴백과 미해금 TMI 숨김을 실제 API 응답으로 확인했다.
- 묶음 검증, `scripts/llmwiki validate`, `scripts/sync-agent-skills --check`, `git diff --check` 통과.
- 기존 Alembic 설정과 SQLite 테스트 정리 경고는 남아 있다. 테스트가 만든 임시 DB는 fixture가 정리했다.
- 작업 브랜치: `feat/gym-trainer-character`. 운영 DB 적용·배포·커밋·푸시는 수행하지 않았다.

- 2·3단계 장면 정정 후 프로필·이야기 테스트 24개와 wiki·skill 동기화·diff 검사를 다시 통과했다. 사진 6컷의 제작 메모도 새 장소·복장·도착 프레임에 맞췄다.

## User-selected Photos

사용자가 원본 이미지를 대표 사진, 1단계 사진, 2단계 사진으로 각각 지정했다. 아래 파일은 바이트를 변경하지 않고 저장했다. `scripts.load_character_media`가 대표 사진(`profile_photo`)과 단계 대표 사진(`stage_photo`) 자리에 연결한다. handle로 실제 캐릭터 id와 stage_no로 실제 단계 id를 찾은 후, 그 id로 S3 키를 만든다. 캐릭터나 해당 단계가 없는 환경은 업로드와 연결을 건너뛴다.

- 대표 사진: `data/character_media_uploads/han-jiwoo-873cce1963af177fb7bf96efcc09f770/original.png` (1122×1402), MD5 `873cce1963af177fb7bf96efcc09f770`.
- 1단계 사진: `data/character_media_uploads/han-jiwoo-d4fbf93f4f354ee74b8626d3f05edabc/original.png` (941×1672), MD5 `d4fbf93f4f354ee74b8626d3f05edabc`.
- 2단계 사진: `data/character_media_uploads/han-jiwoo-5e9541c49b9ff080a6adfc60512acf4c/original.png` (941×1672), MD5 `5e9541c49b9ff080a6adfc60512acf4c`.

단계 대표 사진은 이야기 속 3컷 PHOTO 패널과 다른 슬롯이다. 이번에 지정한 원본 한 장을 반복해서 3컷으로 만들지 않는다. 만남 전 이야기의 추가 사진 제작 메모와 `photos_pending`은 유지한다. 대표 사진과 1·2단계 사진은 등록 코드에 반영했으며, 실제 S3 업로드와 운영 DB 반영은 배포 잡을 실행해야 완료된다.

## Photo and Opening Verification

사진 연결과 벤치 오프닝 수정 후 프로필·스토리 24개, PostgreSQL의 캐릭터 등록·미디어 적재 8개로 총 32개 테스트를 통과했다. 원본 파일 해시 일치, 환경별 실제 id 사용, 대표 사진과 1·2단계 사진 분리, dry-run 무변경, 반복 적재 무중복, 없는 캐릭터의 업로드 건너뛰기를 확인했다. S3는 모의 업로드로 검사했으며 운영 업로드는 실행하지 않았다.

## Stage 3 Photo

사용자가 3단계 대표 사진을 추가 지정했다. 원본은 `data/character_media_uploads/han-jiwoo-252247017e5a921d5979959456fe8905/original.png` (941×1672), MD5 `252247017e5a921d5979959456fe8905`다. `stage_photo`, stage_no=3으로 연결하고 원본 해시를 보존했다. 사진의 실내 운동 벤치·흰 집업·턱을 괸 자세·옆의 가방/물병/수건에 맞춰 도입과 도착 장면을 조정했다. 운동 구역의 큰 조명이 꺼지고 마감 조명이 남아 있는 설정이다. 먼저 불러 잠깐 앉히는 흐름과 “왜 불렀어요? 할 말 있어요?” 오프닝은 유지한다. 대표 사진과 1~3단계 사진의 네 자리가 모두 지정됐으며, 운영 업로드·배포는 아직 실행하지 않았다.

3단계 사진 추가 후 스토리 14개와 실제 PostgreSQL의 네 사진 연결 검사 1개를 다시 통과했다. 네 원본의 해시 일치와 대표 사진·각 단계 슬롯 분리를 확인했다. 운영 업로드는 실행하지 않았다.


## Stage 1 Videos and Deployment Request

사용자가 지정한 실패·오프닝·성공 영상 원본을 바이트 변경 없이 저장했다. 상세 해시와 역할은 `data/character_media_uploads/han-jiwoo-videos.json`에 기록한다. 성공·실패 영상은 `stage_success`·`stage_fail`로 1단계에 연결한다. 고정 오프닝 재생은 기존 단계 미리보기와 다른 기능이다. 오프닝 원본은 보관하며 전용 슬롯·클라이언트 재생 연결은 후속 작업으로 남긴다.

사용자가 영상통화 영상 생성 준비를 위한 서버 배포를 요청했다. 최신 main의 힌디어 migration 125 뒤에 등록 migration을 126으로 배치한다. dev 배포에서 캐릭터와 3단계 ID를 발급하고 사진·결과 영상·프로필·이야기를 적재한다. 음성·통화 클립·chat-svc 발행 전까지 공개·통화·채팅 활성 플래그는 false다. 배포 완료 여부는 실제 CI와 배포 잡 결과로 확인한다.

## Deployment Verification

최신 main 통합 후 프로필·이야기·힌디어 회귀를 확인하고, disposable PostgreSQL에서 등록 및 미디어 잡 테스트 9개를 통과했다. 이미지 4개와 결과 영상 2개의 실제 ID 연결·원본 해시·멱등 등록을 검증했다. 단일 migration head를 유지한다. 실제 dev 반영 결과는 배포 완료 후 별도로 기록한다.

## Stage 2 Outcome Videos

사용자가 스테이지 2 성공·실패 영상 원본을 지정했다. 두 파일을 바이트 변경 없이 보관하고 `han-jiwoo`의 2단계 `stage_success`·`stage_fail` 슬롯에 배포 잡으로 연결한다. 원본 음성을 유지한다. 역할·파일 크기·MD5·SHA-256은 `data/character_media_uploads/han-jiwoo-videos.json`에 기록한다.

- `stage_success`: `han-jiwoo-b990667df037696f0721b8daf6e8501d/original.mp4`, 10,508,761 bytes.
- `stage_fail`: `han-jiwoo-d5e8ddbe3be35c90bc9b099650a338d8/original.mp4`, 14,858,224 bytes.

## Stage 2 Opening Video

사용자가 추가로 지정한 2단계 소개 영상도 원본 음성과 바이트를 보존했다. `han-jiwoo-d17f4193c9ed3cbf678666ba6264a8e5/original.mp4` (14,763,092 bytes)을 `stage_opening`, stage_no=2로 manifest에 기록한다. 기존 1단계와 마찬가지로 자동 재생 전용 슬롯은 미구현이며, `stage_preview`로 잘못 연결하지 않는다.

## Stage 2 Verification

스테이지 2 성공·실패·소개 영상 3개 모두 영상과 음성 스트림 전체 디코딩을 통과했다. 파일 원본과 저장본의 바이트 일치 및 MD5·SHA-256을 확인했다. 격리 PostgreSQL DB에서 캐릭터 등록과 미디어 적재 테스트 10개가 통과했으며, 1·2단계 결과 슬롯 분리와 재실행 중복 방지를 검증했다.
