from pydantic import BaseModel


class FollowResponse(BaseModel):
    character_id: int
    following: bool
    follower_count: int
