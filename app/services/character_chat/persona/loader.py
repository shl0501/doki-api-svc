"""페르소나 spec·카드 파일 로더 (poc persona_file.py/json_file.py 계약의 재작성).

파일 네이밍: {handle}.persona.json / {handle}.card.minimal.json — poc 로더의
{character_id}.persona.json 규칙 유지 (스펙 §9.4). build-once/read-only라 lru_cache.
"""

from functools import lru_cache
from pathlib import Path

from app.services.character_chat.card_loader import JSONCharacterCardProvider
from app.services.character_chat.character import CharacterCard
from app.services.character_chat.persona.spec import PersonaSpec


def has_persona_file(data_dir: str, handle: str) -> bool:
    """손으로 쓴 페르소나 파일이 있는 레거시 캐릭터인지 본다.

    없으면 호출측이 DB(character 행)에서 spec 을 만든다 — 프로덕트에서 캐릭터를
    추가할 때 파일 배포가 필요 없어야 하기 때문이다.
    """

    return (Path(data_dir) / f"{handle}.persona.json").is_file()


@lru_cache(maxsize=16)
def load_persona_spec(data_dir: str, handle: str) -> PersonaSpec:
    path = Path(data_dir) / f"{handle}.persona.json"
    return PersonaSpec.model_validate_json(path.read_text(encoding="utf-8"))


@lru_cache(maxsize=16)
def load_character_card(data_dir: str, handle: str) -> CharacterCard:
    return JSONCharacterCardProvider(Path(data_dir) / f"{handle}.card.minimal.json").load()
