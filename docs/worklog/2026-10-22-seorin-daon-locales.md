# 윤서린·정다온 만남 전 이야기·프로필 카드 en·ja·hi·es (2026-10-22)

## 무엇을 바꿨나
- `data/character_profile_cards.json`: `yoon-seorin`·`jung-daon` 카드를 en·ja·hi·es 네 언어로 추가(8장). 서린의 ko 카드에는 없던
  name·tagline·description·job·hobby·likes·tmi 는 등록 마이그레이션 `133_register_yoon_seorin.py` 의 한국어 정본을 옮겼다.
- `data/approved_stage_stories.json`: 두 캐릭터 1~3단계 만남 전 이야기를 네 언어로 추가(24편). 패널 번호·종류·선택지 id·사진 URL·
  `prologue_panel_nos`·`layout` 은 ko 와 같고 글만 다르다(스크립트가 ko 항목을 복제해 텍스트만 바꿨다).
- `app/services/content_localization.py` `_STAGE_LABELS` 에 정다온 4단계(FREE_CHAT) 표시명 `자유 통화` 추가 — 다른 언어에서 "Stage 4" 로
  나가던 것. 단위 테스트 `tests/test_content_localization_labels.py`.
- 테스트: `test_interactive_stage_stories.py` 전체 150편·언어별 30; 서린 등록 테스트는 ko 카드만 적재(번역 카드는 배포 잡 몫);
  `test_missing_foreign_stage_copy…` 는 정다온 대신 번역 없는 가짜 핸들로.
- 이름 표기: 윤서린 = Yoon Seorin / ユン・ソリン / यून सोरिन, 정다온 = Jung Daon / チョン・ダオン / जंग दाओन.

## 왜
WEB 화면 번역(frontend `feat/web-i18n-semantic-keys`)을 끝낸 뒤 영어 화면에 두 캐릭터만 한국어 이름·직업·소개·태그로 남았다.
서버는 요청 언어 카드가 없으면 한국어 카드·`character` 정본으로 떨어지고(`profile_fields.py`), 이야기는 `null` 을 준다. 두 캐릭터는
한국어 항목만 있었다(#111, #133 등록 뒤 번역이 뒤따르지 않음). ADR-0029 의 "같은 모양 항목을 `locale` 만 바꿔 더한다" 규칙 그대로다.

## 검수(2026-10-22, #193 병합 뒤 후속)
- 사용자 지시로 원어민 대신 언어별 Claude(Opus) 검수자가 초안을 원문과 한 줄씩 대조해 실제 오류만 고쳤다(제자리 수정 65줄):
  en 20건(사복→"out of her scrubs", 번호표→"queue ticket", 단·복수 불일치, 직역투), ja 18건(「もともと」 오역, 「ずっと」 중의성,
  과거형 통일, 店長 용어 통일), hi 12건(존대 누락 `आपकी`, 화자 남성형 노출 둘을 중립형으로, 성 일치 오류), es 15건(usted/tú 혼용 한 줄,
  `tiendita`→`tienda de conveniencia`, 태그 `tsundere`→`seriaytierna`, 성별 드러내는 `ninguno`→`nadie`).
- 한국어 원문의 모순 하나는 그대로 두었다(서린 1단계 3번 패널: 대사는 "손목 다치신 분"인데 서술은 "내 이름을 불렀다") — 기획 판단 필요.
- `card.description` 은 모델이 `Text` 라 길이 제한이 없다(검수자들이 255자 규칙을 물어 옴).

## 지금 진행 중인 것
- 네 언어 전부 Claude 초안 + Claude 검수다. 사람 원어민 확인은 아직 없다.
  es 는 기존 판과 같은 멕시코식 어휘를 따랐고, hi 는 데바나가리다.
- 번역에서 정한 것(검수 때 볼 곳): 태그 "무뚝뚝다정"은 en `quietly kind`·ja `無愛想で優しい`·hi `रूखी-मीठी`·es `tsundere`(12자 안에 담을 스페인어가 없어
  장르 관용어), "말대신커피"는 es `hablaconcafé`. 서린의 호칭은 병원 장면(1·2단계) es `usted`→3단계 `tú`, hi 는 간호사를 `सिस्टर`. 화자 성별은
  원문처럼 드러내지 않았으나 hi 는 1인칭 동사 때문에 서린 소개 두 곳이 남성형(레퍼런스 7명과 같은 꼴). 음식은 음역+짧은 설명(예: "Perilla kalguksu
  (noodle soup)"). "사진 찍고 오시면"은 네 언어 모두 병원 맥락의 엑스레이로 옮겼다.
- 병합되면 배포 잡 `load_stage_intro_panels` 가 dev 에 적재한다. 확인: `GET /api/v1/characters/13?locale=en`(정다온)과 윤서린 id 로
  name·job·description·tags·`stages[].story` 가 각 언어인지, 한국어 응답은 전과 같은지. prod 는 승격 때 같은 잡이 돈다.
- 목소리는 범위 밖: 정다온은 ko Voice 만, 윤서린은 Voice 없음 → 다른 언어로 통화하면 409 `VOICE_LANGUAGE_NOT_AVAILABLE` 그대로(ADR-0025).

## 다음 세션이 알아야 할 것
- 새 캐릭터를 등록할 때 번역 카드·이야기를 같은 PR 에 넣지 않으면 다른 언어 화면에 한국어가 그대로 보인다. 등록 체크리스트에 넣을 것.
- `tests/test_hindi_authored_content.py` 는 처음 힌디어를 저작한 7명만 본다. 두 캐릭터는 그 목록에 넣지 않았다(회귀 범위가 다름).
- 번역 추가 절차(재사용 가능): ko 항목에서 번역 대상 텍스트만 평탄화해 번역표를 만들고, 번역표로 ko 항목을 복제·치환해 덧붙인 뒤 구조 동일성·
  길이 제한(relationship 100, 카드 칸 모델 길이)·한글 잔존·태그(4개·12자·`#` 없음)를 검사한다. 이번에는 스크래치 스크립트로 했고 레포에는
  넣지 않았다.
