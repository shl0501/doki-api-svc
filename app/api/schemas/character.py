from typing import Literal

from pydantic import BaseModel, Field, field_validator, model_serializer, model_validator


class StageIntroPage(BaseModel):
    """통화에 들어가기 전 넘겨 읽는 소개 한 장."""

    page: int
    title: str
    #: 제목 아래 한 줄. 없는 장이 더 많다.
    body: str | None = None
    #: 이 장에 깔 사진. 없으면 앱이 그 단계 사진으로 떨어진다.
    image: str | None = None


class StageIntroChoice(BaseModel):
    id: str = Field(min_length=1, max_length=100)
    text: str = Field(min_length=1)
    response: str = Field(min_length=1)
    response_type: Literal["MESSAGE", "MONOLOGUE"] = "MESSAGE"

    @field_validator("id", "text", "response")
    @classmethod
    def reject_blank_choice(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("choice fields cannot be blank")
        return value


#: photo_chat 연출 속도 키. 앱 명세(frontend docs/specs/2026-10-05-stage-photo-chat.md)와 같은 목록이다.
STAGE_INTRO_TIMING_KEYS = frozenset({
    "typing_ms", "message_gap_ms", "char_ms", "sub_char_ms", "prologue_hold_ms", "sub_hold_ms",
    "photo_loading_ms", "photo_hold_ms", "expand_ms", "crossfade_ms", "choice_confirm_ms",
})


#: photo_chat 연출의 서버 기본값(ms). 스테이지의 `timing` 이 같은 키를 주면 그 값이 이긴다.
#: 앱 기본값을 바꾸려면 재심사가 필요하므로 여기서 덮어쓴다.
#: - prologue_hold_ms: 검은 화면 상황 설명이 다 써진 뒤 지우기 시작할 때까지(앱 기본 1000). 2026-10-18 700→1500→2000, 2026-10-20 1300.
#: - sub_hold_ms: 장면 자막이 다 써진 뒤 다음으로 넘어갈 때까지(앱 기본 900). 2026-10-18 900→1500→2000, 2026-10-20 1300.
PHOTO_CHAT_DEFAULT_TIMING: dict[str, int] = {"prologue_hold_ms": 1300, "sub_hold_ms": 1300}


class StageIntroPresentation(BaseModel):
    """The approved cover and prologue, presented before the message feed."""
    title: str = Field(min_length=1, max_length=200)
    subtitle: str = Field(min_length=1, max_length=300)
    relationship: str = Field(min_length=1, max_length=100)
    place: str = Field(min_length=1, max_length=200)
    time: str = Field(min_length=1, max_length=100)
    prologue_panel_nos: list[int] = Field(min_length=1, max_length=5)
    #: 화면 형식. "photo_chat" 이면 사진이 배경이 되는 채팅 화면으로 그린다. 없으면 기존 화면.
    #: 서버가 스테이지마다 켜고 끈다 — 앱은 값이 없거나 모르는 값이면 기존 화면을 쓴다.
    layout: Literal["photo_chat"] | None = None
    #: photo_chat 마지막에 그녀가 처음 건네는 한마디. 없으면 그 단계를 건너뛴다.
    ending_line: str | None = Field(default=None, min_length=1, max_length=200)
    #: 연출 속도(ms) 덮어쓰기. 키는 STAGE_INTRO_TIMING_KEYS 안에서만 받는다 — 오타 난 키가
    #: 조용히 무시되면 왜 안 바뀌는지 찾기 어렵다. 앱은 모르는 키를 무시한다.
    timing: dict[str, int] | None = None

    @model_serializer(mode="wrap")
    def omit_unset_options(self, handler):
        # 새 칸은 쓰는 스테이지에만 싣는다 — 옛 화면 스테이지의 응답 모양은 그대로 둔다.
        data = handler(self)
        if data.get("layout") == "photo_chat":
            data["timing"] = {**PHOTO_CHAT_DEFAULT_TIMING, **(data.get("timing") or {})}
        for key in ("layout", "ending_line", "timing"):
            if data.get(key) is None:
                data.pop(key, None)
        return data

    @field_validator("timing")
    @classmethod
    def known_timing_keys(cls, value: dict[str, int] | None) -> dict[str, int] | None:
        if value is None:
            return value
        unknown = set(value) - STAGE_INTRO_TIMING_KEYS
        if unknown:
            raise ValueError(f"unknown timing keys: {sorted(unknown)}")
        if any(not 0 <= v <= 10_000 for v in value.values()):
            raise ValueError("timing values must be 0..10000 ms")
        return value

    @field_validator("prologue_panel_nos")
    @classmethod
    def unique_prologue_numbers(cls, value: list[int]) -> list[int]:
        if any(n < 1 for n in value) or len(set(value)) != len(value):
            raise ValueError("prologue panel numbers must be positive and unique")
        return value


class StageIntroProfile(BaseModel):
    """PHOTO 패널이 '그녀의 메신저 프로필 사진'일 때 함께 보이는 이름과 상태 메시지.

    채팅방 모드의 앱은 이 패널을 장면 사진이 아니라 프로필 원형을 눌러 여는 사진으로
    그린다. 모르는 필드를 무시하는 옛 앱에는 평범한 사진 패널로 보인다.
    """

    name: str = Field(min_length=1, max_length=100)
    status: str | None = Field(default=None, max_length=200)

    @field_validator("name")
    @classmethod
    def name_not_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("profile name must not be blank")
        return value


class StageIntroPanel(BaseModel):
    """만남 전 이야기의 패널 한 칸(독백·사진·연락·선택·도착).

    앱은 패널을 순서대로 그리는 렌더러다 — **모르는 `type` 은 조용히 건너뛴다**는
    계약이다. 새 타입 콘텐츠를 적용하기 전에 지원하는 클라이언트를 배포한다.
    """

    no: int
    #: MONOLOGUE(속마음 말풍선) · PHOTO(사진+캡션) · TRANSITION(전환 라인). 늘어날 수 있다.
    type: str
    #: 독백·전환의 본문, 사진의 캡션. 줄바꿈 `\n` 포함.
    text: str | None = None
    image: str | None = None
    presentation: StageIntroPresentation | None = None
    choices: list[StageIntroChoice] | None = None
    label: str | None = Field(default=None, max_length=200)
    action_text: str | None = Field(default=None, max_length=100)
    #: PHOTO 에만 온다. 있으면 이 사진은 그녀의 프로필 사진이다(`StageIntroProfile`).
    profile: StageIntroProfile | None = None

    @model_validator(mode="after")
    def validate_interactive_panel(self):
        if self.profile is not None and self.type != "PHOTO":
            raise ValueError("profile belongs only to PHOTO")
        if self.type == "CHOICE":
            if not self.choices or not 2 <= len(self.choices) <= 4:
                raise ValueError("CHOICE requires 2..4 options")
            if len({c.id for c in self.choices}) != len(self.choices):
                raise ValueError("choice ids must be unique within a panel")
        elif self.choices is not None:
            raise ValueError("choices belong only to CHOICE")
        if self.type == "ARRIVAL" and not (self.action_text or "").strip():
            raise ValueError("ARRIVAL requires an action_text")
        if self.type != "ARRIVAL" and self.action_text is not None:
            raise ValueError("action_text belongs only to ARRIVAL")
        return self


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
    #: 첫 마디는 카탈로그에 없다 — 문장은 `opening:stream` 의 `output_ready`(`segments`)로,
    #: 소리는 다른 턴처럼 회선으로 온다.
    #: 넘겨 읽는 소개. 비어 있으면 앱이 `story` 로 떨어진다.
    intro: list[StageIntroPage] = Field(default_factory=list)
    #: 웹툰 인트로(독백+사진). 값이 있으면 새 앱은 `intro` 대신 이걸 그린다 — DB 에
    #: 패널을 채우는 순간 전환되고, 행을 지우면 구형으로 돌아간다(재심사 없는 스위치).
    #: 구버전 앱은 모르는 필드라 무시하고 `intro` 를 계속 쓴다.
    intro_panels: list[StageIntroPanel] = Field(default_factory=list)


class ProfileTmiItem(BaseModel):
    """가까워지며 알게 되는 TMI 한 줄.

    `reveal_stage` 단계에 닿아야 열린다(0=처음부터). 아직 못 닿은 줄은 `locked` 이고
    `text` 가 없다 — 문장은 열린 뒤에만 내려간다.
    """

    text: str | None = None
    reveal_stage: int = 0
    locked: bool = False


class CharacterProfileResponse(BaseModel):
    id: int
    name: str | None
    #: 카드·리스트용 훅 한 줄. 상세 소개는 description.
    tagline: str | None = None
    handle: str | None
    gender: str | None
    #: `gender` 를 정규화한 관계 호칭 — `girlfriend` | `boyfriend`(남자 캐릭터). 비거나
    #: 낯선 값은 `girlfriend`. 앱은 이 값으로 "여자친구/남자친구" 문구를 고른다.
    partner: Literal["girlfriend", "boyfriend"] = "girlfriend"
    age: str | None
    description: str | None
    job: str | None
    height: str | None
    hobby: str | None
    likes: str | None
    tmi: str | None
    # 프로필 카드 항목. 요청한 콘텐츠 언어의 값이 없으면 한국어 값이 온다.
    mbti: str | None = None
    favorite_foods: str | None = None
    favorite_drink: str | None = None
    dislikes: str | None = None
    ideal_date: str | None = None
    everyday_habit: str | None = None
    #: 단계별로 열리는 TMI. 구버전 앱은 모르는 필드라 무시하고 `tmi` 한 줄을 계속 쓴다.
    tmi_items: list[ProfileTmiItem] = Field(default_factory=list)
    #: 성격·분위기·관심사 해시태그(최대 4개, `#` 없음). 요청한 언어 카드 → 한국어 카드 순.
    #: 비어 있으면 앱은 `hobby` 에서 낱말을 뽑아 대신 그린다.
    tags: list[str] = Field(default_factory=list)
    #: 이 응답의 신상·만남 전 이야기를 고른 콘텐츠 언어(`ko`·`en`·`ja`·`hi`).
    content_locale: str = "ko"
    audience_rating: str = "ALL"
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
    #: 이 캐릭터와 통화할 수 있는 콘텐츠 언어(Voice 가 있고 대화 콘텐츠도 발행된 언어).
    #: 계정 언어가 여기 없으면 통화 시작이 409 `VOICE_LANGUAGE_NOT_AVAILABLE` 이다 — 앱은 통화
    #: 화면에 들어가기 전에 같은 안내를 띄운다. null 이면 언어로 막지 않는 캐릭터다(chat-svc 미위임).
    call_locales: list[str] | None = None
    #: 통화에서 고를 수 있는 단계들. 잠긴 것도 함께 준다 — 앱이 "다음에 열려요"를
    #: 보여 줄 수 있어야 한다.
    stages: list[CallStageOption] = []
    # 이 회원×캐릭터의 게이지 위치. offset(지나온 챕터 목표 합)과 score(이번 챕터 점수)의
    # 합이다. 비로그인이면 빈 사전.
    affinity: dict[str, int] = {}
