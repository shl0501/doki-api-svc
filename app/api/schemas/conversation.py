from datetime import datetime
from typing import Any, Literal, Optional

from pydantic import BaseModel, Field, field_validator

from app.models.character.character_clip import ClipStage
from app.services.chat_stream.observation import sanitize_observation


class ActiveCallSummary(BaseModel):
    """목록에서 '이어하기'를 그리기 위한 열린 통화 요약. 턴 수는 GET /calls/{id} 에 있다."""

    call_id: int
    mission_stage: Optional[int] = None
    started_at: Optional[datetime] = None


class ConversationRow(BaseModel):
    character_id: int
    character_name: Optional[str]
    handle: Optional[str]
    preview: Optional[str]
    last_message_at: Optional[datetime]
    urgent: bool
    # 목록 아바타용. 등록된 프로필 사진이 없으면 null 이고 클라이언트는 기본 아트로 떨어진다.
    profile_photo_url: Optional[str] = None
    # 이 회원과 이 캐릭터의 관계 단계. 0=첫 미션 전, 3=여자친구.
    stage: int = 0
    #: 정산·포기 전인 열린 통화. 있으면 앱은 새 통화 대신 이어하기 배지를 그린다.
    active_call: Optional[ActiveCallSummary] = None
    is_pinned: bool = False
    notifications_muted: bool = False


class ConversationPreferences(BaseModel):
    is_pinned: bool
    notifications_muted: bool


class ConversationPreferencesUpdate(BaseModel):
    is_pinned: Optional[bool] = None
    notifications_muted: Optional[bool] = None


class ConversationListResponse(BaseModel):
    conversations: list[ConversationRow]


class ChatPhoto(BaseModel):
    """캐릭터가 채팅에 보낸 사진.

    locked=true 인 사진은 url 이 null 이다 — 원본 주소는 어느 클라이언트에도 싣지 않는다.
    대신 흐린 사본을 preview_url 로 준다(사본이 없으면 null). 클라이언트는 그 위에 해금 버튼을
    띄운다. 해금은 POST /characters/{id}/photos/{photo_id}/unlock 로 한다.
    """

    message_id: int
    photo_id: int
    url: Optional[str] = None
    preview_url: Optional[str] = None
    title: Optional[str] = None
    locked: bool = False
    unlock_cost: Optional[int] = None


class MessageItem(BaseModel):
    id: int
    role: Optional[str]
    message_type: Optional[str]
    content: Optional[str]
    call_id: Optional[int]
    created_at: datetime
    # message_type='photo' 인 행에만 채워진다. 잠금 여부는 조회 시점 기준으로 다시 판정한다.
    photo: Optional[ChatPhoto] = None


class MessageListResponse(BaseModel):
    messages: list[MessageItem]
    next_cursor: Optional[str] = None


class EndCallRequest(BaseModel):
    """통화 종료.

    `mission_cleared` 는 **더 이상 읽지 않는다**(ADR-0017). ADR-0015 가 Open Question 으로
    남겼던 "서버 판정 규칙이 정해지면 이 필드는 무시한다"가 실행된 것이다 — 성패의 정본은
    chat-svc 정산 하나다. 필드는 앱 배포가 끊길 때까지 받기만 하고 제거는 그때 한다.
    """

    mission_cleared: Optional[bool] = None


class CallFields(BaseModel):
    """통화 시작·종료·조회 응답이 공유하는 통화 필드."""

    call_id: int
    status: str
    started_at: datetime
    ended_at: Optional[datetime] = None
    #: 이 통화가 도전한 단계.
    mission_stage: Optional[int] = None
    mission_cleared: Optional[bool] = None
    #: 종료 후 이 캐릭터와의 현재 단계. 0..3
    stage: Optional[int] = None
    #: 판정을 보여 주는 결말 영상. 도전한 단계(mission_stage)의 성공본·실패본 중
    #: mission_cleared 에 맞는 쪽이다. 아직 안 만든 단계면 null 이고, 그러면 앱은
    #: 결말 영상 없이 넘어간다.
    result_video_url: Optional[str] = None
    #: 정산이 만든 캐릭터의 마지막 대사(수락·거절). chat-svc 가 판정과 함께 쓴다.
    #: 앱이 고백 문장을 지어내 채팅으로 보내는 대신 이걸 결말 화면에 띄운다.
    final_dialogue: Optional[str] = None
    #: 왜 그렇게 판정됐는지. 실패 안내에 쓴다.
    reason_codes: list[str] = []
    #: 이 캐릭터 FREE_CHAT에서 누적한 턴 — 앱이 "관계도: N"으로 보여 주는 값이다.
    #: 누적의 정본은 chat-svc run 원장이라 통화 시작·종료 시점 기준이고, 이번 통화의
    #: 새 턴은 다음 응답부터 반영된다. None이면 읽기에 실패한 것이므로 표시를 숨긴다.
    turn_count: Optional[int] = None


class CallBilling(BaseModel):
    """여자친구 통화의 분 과금 상태(`services.credit.call_billing`).

    `per_minute` 가 0 이면 이 통화는 분 과금을 하지 않고(가격 0·게스트·해외 무료) `billed_until`
    은 null 이다. 0 보다 크면 앱은 `billed_until` 5초 전에 `POST /calls/{id}/tick` 을 부른다.
    """

    per_minute: int
    billed_until: Optional[datetime] = None
    billed_minutes: int = 0


class CallTickResponse(BaseModel):
    """POST /calls/{id}/tick. 여자친구 통화가 아니거나 가격이 0 이면 `per_minute` 0·`billed_until` null."""

    billed_until: Optional[datetime] = None
    billed_minutes: int = 0
    per_minute: int = 0
    credit_balance: int


class CallResponse(CallFields):
    """POST …/calls, POST /calls/{id}/end."""

    #: 살아 있는 지난 통화로 돌아갔고 그 run 에 사용자 발화가 있다(이어하기). 클라이언트는
    #: 오프닝을 요청하지 않고 GET /calls/{id} 로 지난 전사를 그린 뒤 입력부터 이어간다.
    #: 오프닝만 듣고 나간 판이나 같은 화면의 중복 요청은 false 다.
    resumed: bool = False
    #: 여자친구 통화면 분 과금 상태. 첫 1분은 통화를 열 때 이미 냈다. 아니면 null.
    #: 통화 시작 응답에만 싣는다(종료 응답은 null).
    billing: Optional[CallBilling] = None


class CallSessionMessage(BaseModel):
    """chat-svc run 전사 한 줄. turn 0 은 캐릭터 첫 마디다."""

    turn_no: int
    role: Literal["user", "character"]
    text: str


class CallSessionAffinity(BaseModel):
    """이 판의 호감도. 이어하기로 돌아왔을 때 게이지를 지금 점수로 채운다.

    값은 턴 스트림의 `assessment_ready.affinity` 와 같은 원장에서 온다 — 둘이 어긋나지 않는다.
    """

    score: int
    target: int
    #: 마지막으로 평가된 사용자 턴. 아직 평가가 없으면 None.
    last_turn_no: Optional[int] = None
    last_turn_total: Optional[int] = None
    top_category: Optional[str] = None


class CallSession(BaseModel):
    """통화에 묶인 chat-svc run 의 현재 스냅샷. 전사의 정본은 저쪽이라 복사본을 두지 않는다."""

    #: chat-svc chapter.status 원문. ACTIVE | RESOLVING | COMPLETED | ABANDONED
    run_status: str
    turns_used: Optional[int] = None
    #: 0 이면 발화는 못 받고 종료(정산)만 남았다. FREE_CHAT 은 None.
    turns_remaining: Optional[int] = None
    turn_limit: Optional[int] = None
    messages: list[CallSessionMessage] = []
    #: 공략도가 없는 판(FREE_CHAT 등)이거나 chat-svc 가 블록을 못 실었으면 null.
    affinity: Optional[CallSessionAffinity] = None


class CallDetailResponse(CallFields):
    """GET /calls/{id}. 통화 필드 + run 세션. run 이 없거나 chat-svc 를 못 읽으면 session 은 null."""

    session: Optional[CallSession] = None


class SendMessageRequest(BaseModel):
    message: str
    #: 앱이 스트리밍 게이트웨이에 연 음성 채널 id.
    #:
    #: 있으면 서버가 mp3 를 만들지 않는다 — 4초 넘게 걸리는데 그 경우 앱이 안 쓴다.
    #: **capability 다.** 아는 쪽이 그 채널로 소리를 낼 수 있으므로 로그에 남기지 않는다.
    tts_client_id: str | None = None
    # 이번 통화가 어느 관계 단계인지(ADR-0015). 단계마다 의상·장소가 통째로 다르므로
    # 이 값이 없으면 대기 영상은 N단계인데 반응·발화만 1단계로 나와 옷이 바뀐다.
    #
    # 지금은 클라이언트가 알려 준다 — member_character.stage 컬럼이 생기면 서버가 직접
    # 읽고 이 필드는 무시하면 된다. 안 보내면 기존 동작(1단계)이라 하위 호환된다.
    stage: int = ClipStage.DEFAULT
    #: 카메라 관찰(관찰 계약 v1). 스트림 턴(`ChatStreamRequest.observation`)과 같은 검사를
    #: 거쳐 chat-svc `/messages` 로 넘긴다. 틀리면 None 이 될 뿐 422 는 없다. 저장하지 않는다.
    observation: dict[str, Any] | None = None

    @field_validator("observation", mode="before")
    @classmethod
    def _sanitize_observation(cls, value: object) -> dict[str, Any] | None:
        return sanitize_observation(value)

    @field_validator("stage")
    @classmethod
    def _valid_stage(cls, value: int) -> int:
        if value not in ClipStage.ALL:
            raise ValueError(f"stage must be one of {sorted(ClipStage.ALL)}")
        return value

    @field_validator("message")
    @classmethod
    def _not_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("message must not be blank")
        return value


class ReplyItem(BaseModel):
    message_id: int
    reply: str


class PlaybackClip(BaseModel):
    clip_key: str
    url: str
    # speaking 전용: 역재생본. 정재생 T초 뒤 (길이-T) 지점부터 이어 재생해 되감는다.
    reverse_url: str | None = None
    title: str | None = None
    mood: str | None = None
    mood_from: str | None = None


class FollowupPickRequest(BaseModel):
    """방금 캐릭터가 한 말. 이걸 보고 뒤에 이어 붙일 행동 클립을 고른다."""

    reply_text: str = Field(min_length=1, max_length=2000)
    #: 그 직전에 사용자가 한 말. 있으면 같이 보고 고른다 — 농담을 쳤는지,
    #: 화를 냈는지는 캐릭터 대사만으로는 안 드러날 때가 많다.
    user_message: str = Field(default="", max_length=2000)
    #: 이 통화가 도는 단계. 단계마다 의상·장소가 통째로 다르므로 반드시
    #: 화면이 고른 값을 써야 한다 — 회원의 DB 단계로 추측하면 옷이 바뀐다.
    stage: int | None = Field(default=None, ge=1)


class FollowupPickResponse(BaseModel):
    """캐릭터 발화에 맞춰 고른 클립.

    kind 가 갈래다:
      emotion   감정 표현 — 말이 끝난 뒤 튼다
      speaking  딱 맞는 감정이 없을 때의 기본 연출 — TTS 가 나오는 동안 튼다
    speaking 이면서 clip 이 null 이면 그 캐릭터에 말하기 클립도 없는 것이다.
    """

    clip: PlaybackClip | None = None
    kind: str = "emotion"
    #: 고른 클립의 무드. 재생이 끝난 뒤 idle 을 이 무드로 잇는다.
    mood: str | None = None
    #: dev 전용 판단 근거(모델·순위·확률·걸린 시간). 운영(APP_ENV=prod) 응답에는 없다.
    pick_debug: dict | None = None


class PlaybackPlanItem(BaseModel):
    """통화 화면 재생 계획 — reaction -> speaking -> followup 순으로 재생하고 idle 무드로 돌아간다."""

    mood: str
    reaction: PlaybackClip | None = None
    speaking: PlaybackClip | None = None
    followup: PlaybackClip | None = None


class SendMessageResponse(BaseModel):
    replies: list[ReplyItem]
    room_id: int
    model: str
    # 미디어 키 계약 예약 (스펙 §4) — v1은 항상 빈 문자열, 클라이언트는 빈 값이면 재생 스킵
    audio_media_key: str = ""
    video_media_key: str = ""
    # 응답을 읽는 음성(mp3). TTS 미설정·실패면 null 이고 클라이언트는 무음으로 재생한다.
    # 재생 길이는 싣지 않는다 — 클라이언트가 로드하며 정확한 값을 얻고, 그 값으로 발화
    # 영상의 왕복 구간을 맞춘다(글자 수 추정보다 정확하다).
    audio_url: str | None = None
    # 통화 화면 재생 계획. 등록된 클립이 없으면 null 이고 클라이언트는 재생을 스킵한다.
    playback: PlaybackPlanItem | None = None
    # 이번 턴에 캐릭터가 보낸 사진. 없으면 null 이고 클라이언트는 표시를 스킵한다.
    photo: ChatPhoto | None = None

class CallReactionRequest(BaseModel):
    """통화 중 사용자 행동에 캐릭터가 먼저 반응해 달라는 요청. 관찰은 턴과 같은 v1 모양이다."""

    observation: dict[str, Any] | None = None
    tts_client_id: str | None = Field(default=None, min_length=1, max_length=128)

    @field_validator("observation", mode="before")
    @classmethod
    def sanitize(cls, value: object) -> dict[str, Any] | None:
        return sanitize_observation(value)


class CallReactionResponse(BaseModel):
    #: 캐릭터가 먼저 건넨 한마디. ttsClientId 를 보냈으면 같은 음성 회선으로 소리도 나간다.
    dialogue: str
    #: 반응한 행동(관찰 키).
    key: str
    #: 다음 발화의 `asides` 에 그대로 실어 보낼 서명 토큰. 10분 안에만 유효하다.
    aside_token: str
    #: 스테이지 통화에서 남은 먼저 반응 수. 여자친구 통화는 null.
    remaining: int | None = None
