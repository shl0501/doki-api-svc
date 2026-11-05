from pydantic import BaseModel


class OfferwallProviderItem(BaseModel):
    """앱·웹이 띄울 오퍼월 하나. `url` 에는 이 회원의 식별자가 이미 들어 있다."""

    provider: str
    title: str
    url: str
