from typing import Optional

from pydantic import BaseModel


class CharacterCard(BaseModel):
    id: int
    name: Optional[str]
    handle: Optional[str]
    description: Optional[str]
    follower_count: Optional[int]
    online: bool

    @classmethod
    def from_model(cls, c) -> "CharacterCard":
        return cls(
            id=c.id,
            name=c.name,
            handle=c.handle,
            description=c.introduce,
            follower_count=c.total_follower,
            online=bool(c.is_online),
        )


class CharacterListResponse(BaseModel):
    characters: list[CharacterCard]
    next_cursor: Optional[str] = None
