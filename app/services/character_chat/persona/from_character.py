"""DB의 character 행에서 페르소나 spec·카드를 만든다.

캐릭터 정보의 원본은 `character` 테이블이다. 관리 화면에서 캐릭터를 만들면 파일을 따로
배포하지 않고 바로 대화가 가능해야 하므로, 로컬 JSON(`data/characters/*.json`)에 의존하지
않는다. 레거시 캐릭터(vivian) JSON은 tests/fixtures/characters에서 테스트용으로만 보관한다.

DB 컬럼 → 페르소나 매핑:
    name/description  -> identity.name / identity.background
    job·height·hobby·likes·tmi -> identity.facts (문장으로 풀어서)
"""

from __future__ import annotations

from app.models.character.character import Character
from app.services.character_chat.character import CharacterCard
from app.services.character_chat.persona.spec import Identity, PersonaSpec, VoiceSpec

# 캐릭터 개별 설정과 무관하게 모든 캐릭터가 지키는 최소 안전 규칙.
BASE_BOUNDARIES: tuple[str, ...] = (
    "사용자의 행동, 생각, 감정을 대신 서술하지 않는다.",
    "확인되지 않은 기억을 사실처럼 말하지 않는다.",
    "전문 자격이 필요한 조언(의료·법률·투자)을 단정해서 답하지 않는다.",
    "사용자가 취약한 상태일 때 모욕처럼 들릴 수 있는 놀림은 즉시 줄인다.",
)

USER_PREFERENCE_POLICY = (
    "사용자 취향은 대화 속도, 장난의 강도, 감정 거리, 주제 선택을 조정한다. "
    "캐릭터의 고정된 성격과 목소리 자체를 다른 인물로 바꾸지는 않는다."
)


def _facts(character: Character) -> tuple[str, ...]:
    """DB 컬럼을 사실 문장으로 편다. 빈 컬럼은 건너뛴다."""

    out: list[str] = []
    if character.age:
        out.append(f"나이는 {character.age}살이다.")
    if character.job:
        out.append(f"직업/신분은 {character.job}이다.")
    if character.height:
        out.append(f"키는 {character.height}이다.")
    if character.hobby:
        out.append(f"취미는 {character.hobby}이다.")
    if character.likes:
        out.append(f"좋아하는 것은 {character.likes}이다.")
    if character.tmi:
        out.append(str(character.tmi))
    return tuple(out)


def build_persona_spec(character: Character) -> PersonaSpec:
    """character 행만으로 최소 페르소나 spec 을 만든다.

    exemplar_bank·behavioral_policy 는 비운다. 이 값들은 DB에 대응 컬럼이 없고,
    비어 있어도 렌더러가 동작한다(전부 기본값).
    """

    return PersonaSpec(
        identity=Identity(
            name=character.name or (character.handle or "이름 없음"),
            background=character.description or "",
            facts=_facts(character),
            boundaries=BASE_BOUNDARIES,
            user_preference_policy=USER_PREFERENCE_POLICY,
        ),
        voice_spec=VoiceSpec(speech_level="banmal", emoji_policy="sparse"),
    )


def build_character_card(character: Character) -> CharacterCard:
    """character 행만으로 최소 카드를 만든다."""

    persona = character.description or ""
    if not persona:
        bits = [b for b in (character.job, character.age and f"{character.age}살") if b]
        persona = f"{character.name}은(는) {', '.join(bits)}이다." if bits else str(character.name)

    return CharacterCard(
        name=character.name or (character.handle or "이름 없음"),
        persona=persona,
        voice_rules=[],
        boundaries=list(BASE_BOUNDARIES),
        user_preference_policy=USER_PREFERENCE_POLICY,
    )
