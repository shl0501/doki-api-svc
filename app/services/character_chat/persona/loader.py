"""페르소나 spec·카드 파일 로더 (poc persona_file.py/json_file.py 계약의 재작성).

파일 네이밍: {handle}.persona.json / {handle}.card.minimal.json — poc 로더의
{character_id}.persona.json 규칙 유지 (스펙 §9.4). build-once/read-only라 lru_cache.
"""

from functools import lru_cache
from pathlib import Path

from app.services.character_chat.card_loader import JSONCharacterCardProvider
from app.services.character_chat.character import CharacterCard
from app.services.character_chat.persona.spec import PersonaSpec


@lru_cache(maxsize=16)
def load_persona_spec(data_dir: str, handle: str) -> PersonaSpec:
    path = Path(data_dir) / f"{handle}.persona.json"
    return PersonaSpec.model_validate_json(path.read_text(encoding="utf-8"))


@lru_cache(maxsize=16)
def load_character_card(data_dir: str, handle: str) -> CharacterCard:
    return JSONCharacterCardProvider(Path(data_dir) / f"{handle}.card.minimal.json").load()
