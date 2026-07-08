from typing import Optional

from pydantic import BaseModel


class CharacterCard(BaseModel):
    id: int
    name: Optional[str]
    handle: Optional[str]
    description: Optional[str]
    follower_count: Optional[int]
    online: bool


class CharacterListResponse(BaseModel):
    characters: list[CharacterCard]
    next_cursor: Optional[str] = None
