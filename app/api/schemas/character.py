from pydantic import BaseModel


class CharacterProfileResponse(BaseModel):
    id: int
    name: str | None
    handle: str | None
    introduce: str | None
    total_follower: int | None
    gallery_count: int
    is_following: bool | None
