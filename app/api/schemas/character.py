from pydantic import BaseModel


class CharacterProfileResponse(BaseModel):
    id: int
    name: str | None
    handle: str | None
    gender: str | None
    age: str | None
    description: str | None
    job: str | None
    height: str | None
    hobby: str | None
    likes: str | None
    tmi: str | None
    gallery_count: int
    is_following: bool | None
    # 프로필 슬롯(ADR-0010) 미디어 URL. 없으면 null.
    profile_photo_url: str | None = None
    profile_video_url: str | None = None
    # 관계 단계 → 그 단계의 미리보기 영상 URL(ADR-0016). 예: {"3": "https://.../original.mp4"}.
    # 아직 만들지 않은 단계는 키가 없다.
    stage_preview_urls: dict[str, str] = {}
