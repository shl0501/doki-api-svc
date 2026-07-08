from typing import Optional

from pydantic import BaseModel


class MeResponse(BaseModel):
    id: int
    email: Optional[str]
    nickname: Optional[str]
    credit_balance: int
    following_count: int
