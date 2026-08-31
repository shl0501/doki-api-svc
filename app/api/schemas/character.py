from pydantic import BaseModel, Field


class StageIntroPage(BaseModel):
    """통화에 들어가기 전 넘겨 읽는 소개 한 장."""

    page: int
    title: str
    #: 제목 아래 한 줄. 없는 장이 더 많다.
    body: str | None = None
    #: 이 장에 깔 사진. 없으면 앱이 그 단계 사진으로 떨어진다.
    image: str | None = None


class CallStageOption(BaseModel):
    """통화에서 고를 수 있는 단계 하나.

    여자친구가 되면 단계는 '진도'가 아니라 **장면·의상**이 된다 — 오늘 어디서
    만날지 고르는 자리다. 그래서 이름과 잠금 여부를 서버가 준다.
    """

    index: int
    label: str
    #: relationship = 관계 단계 · bonus = 특전(관계를 다 쌓은 뒤 열린다)
    kind: str
    unlocked: bool
    preview_url: str | None = None
    #: 카드에 띄울 정지 사진. 카드가 여러 장 동시에 뜨는 자리라 영상을 다 받으면 무겁다.
    #: 이 값이 있으면 앱은 preview_url 대신 이걸 쓴다. 없으면 예전처럼 영상으로 떨어진다.
    photo_url: str | None = None
    #: 이 단계의 이야기. 통화 전 안내 화면이 소설처럼 읽어 준다. 없으면 앱이
    #: 제 안의 기본 문구로 떨어진다.
    story: str | None = None
    #: 캐릭터가 통화를 열며 던지는 고정 첫 마디.
    opening: str | None = None
    #: 그 첫 마디를 미리 합성해 둔 소리. 진입 화면에서 받아 두었다가 바로 튼다.
    opening_audio: str | None = None
    #: 넘겨 읽는 소개. 비어 있으면 앱이 `story` 로 떨어진다.
    intro: list[StageIntroPage] = Field(default_factory=list)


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
    # 관계 단계 → 그 단계의 대표 사진 URL. 카드를 여러 장 동시에 띄우는 화면(옷 고르기)은
    # 미리보기 영상 대신 이걸 쓴다 — 영상 여러 편을 한 번에 받으면 무겁다.
    stage_photo_urls: dict[str, str] = {}
    # 실제로 통화를 걸 수 있는 단계 목록. 세트가 통째로 없거나 몇 편뿐인 단계는
    # 빠진다 — 앱이 1·2·3 이 늘 있다고 가정하면 빈 통화로 들어가게 된다.
    # 여자친구가 통화 중에 단계를 바꿀 때 고를 수 있는 것이 정확히 이 목록이다.
    available_stages: list[int] = []
    # 이 회원이 이 캐릭터와 어디까지 왔는지(ADR-0015). 0=첫 미션 전, 3=여자친구.
    # 비로그인이면 0. 이 값 하나로 앱의 잠금·뱃지·고백 버튼이 전부 갈린다.
    stage: int = 0
    # 통화 버튼을 열어 줄지. 영상 세트나 대화 콘텐츠가 아직 없는 캐릭터는 false 다.
    call_enabled: bool = True
    #: 통화에서 고를 수 있는 단계들. 잠긴 것도 함께 준다 — 앱이 "다음에 열려요"를
    #: 보여 줄 수 있어야 한다.
    stages: list[CallStageOption] = []
    # 누적 호감도 4축. chat-svc 가 판마다 매기는 점수를 판이 끝날 때 더한 값이다.
    # 저쪽 값은 판이 바뀌면 리셋되지만 이건 쌓인다. 비로그인이면 전부 0.
    affinity: dict[str, int] = {}
