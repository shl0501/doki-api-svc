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
    # 관계 단계 → 그 단계 미션의 결말 영상 URL(ADR-0015). 통화가 끝나 성패가 갈릴 때 튼다.
    # 아직 만들지 않은 단계는 키가 없고, 그러면 결말 영상 없이 넘어간다.
    stage_success_urls: dict[str, str] = {}
    stage_fail_urls: dict[str, str] = {}
    # 실제로 통화를 걸 수 있는 단계 목록. 세트가 통째로 없거나 몇 편뿐인 단계는
    # 빠진다 — 앱이 1·2·3 이 늘 있다고 가정하면 빈 통화로 들어가게 된다.
    # 여자친구가 통화 중에 단계를 바꿀 때 고를 수 있는 것이 정확히 이 목록이다.
    available_stages: list[int] = []
    # 이 회원이 이 캐릭터와 어디까지 왔는지(ADR-0015). 0=첫 미션 전, 3=여자친구.
    # 비로그인이면 0. 이 값 하나로 앱의 잠금·뱃지·고백 버튼이 전부 갈린다.
    stage: int = 0
    # 통화 버튼을 열어 줄지. 영상 세트나 대화 콘텐츠가 아직 없는 캐릭터는 false 다.
    call_enabled: bool = True
    # 누적 호감도 4축. chat-svc 가 판마다 매기는 점수를 판이 끝날 때 더한 값이다.
    # 저쪽 값은 판이 바뀌면 리셋되지만 이건 쌓인다. 비로그인이면 전부 0.
    affinity: dict[str, int] = {}
