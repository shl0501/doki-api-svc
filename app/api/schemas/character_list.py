from typing import Optional

from pydantic import BaseModel


class CharacterCard(BaseModel):
    id: int
    name: Optional[str]
    handle: Optional[str]
    description: Optional[str]

    @classmethod
    def from_model(cls, c) -> "CharacterCard":
        return cls(
            id=c.id,
            name=c.name,
            handle=c.handle,
            description=c.description,
        )


class CharacterListResponse(BaseModel):
    characters: list[CharacterCard]
    next_cursor: Optional[str] = None
