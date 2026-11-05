from typing import Optional

from pydantic import BaseModel, Field

from app.services.character.partner import Partner


class ExploreCharacter(BaseModel):
    """탐색(스와이프) 카드 1장 = 캐릭터 + 탐색용 프로필 영상 + 신상 + 태그."""

    id: int
    #: 이 회원과의 관계 단계(0~3). 비로그인은 0. 앱 단계 캐시가 이 값으로 채워진다.
    stage: int = 0
    #: 통화 버튼을 열어 줄지. 준비가 안 된 캐릭터는 false 다.
    call_enabled: bool = True
    audience_rating: str = "ALL"
    #: 성인 캐릭터를 이 회원이 아직 못 연다(본인인증 전·미성년). 잠긴 카드는 웹이 아니면
    #: 얼굴 축소본만 오고 영상·원본 주소는 null 이다. 프로필·통화는 403 으로 같은 코드를 낸다.
    locked: bool = False
    #: `identity_verification_required` · `adult_required` · `self_declaration_required` ·
    #: `region_restricted`. 열려 있으면 null.
    lock_reason: Optional[str] = None
    name: Optional[str]
    handle: Optional[str]
    gender: Optional[str]
    #: `gender` 를 정규화한 관계 호칭 — `girlfriend` | `boyfriend`. 앱 문구 선택용.
    partner: Partner = "girlfriend"
    age: Optional[str]
    job: Optional[str]
    height: Optional[str]
    description: Optional[str]
    hobby: Optional[str]
    likes: Optional[str]
    tmi: Optional[str]
    # 탐색용 프로필 영상(explore_video)의 CDN URL. 카드 배경에 재생.
    profile_video_url: Optional[str] = None
    # 기본 프로필 사진(profile_photo)의 CDN URL. 영상 로딩 전 포스터 등으로 사용 가능.
    profile_photo_url: Optional[str] = None
    # 카드·목록용 축소본(짧은 변 512px JPEG, 수십~백 KB). 축소본이 아직 없으면 원본과 같은 값,
    # 사진이 없으면 null. 원본(profile_photo_url)의 의미는 바꾸지 않는다 — 앱이 포스터로 크게 쓴다.
    profile_photo_thumbnail_url: Optional[str] = None
    # 프로필 영상의 화질 변형 {이름: URL}. 회선에 따라 클라이언트가 고른다.
    # original 이 기본이고, 느린 회선에서 standard 로 떨어진다.
    variants: dict[str, str] = {}
    # 해시태그(최대 4개, `#` 없음). 프로필 카드의 요청 언어 태그 → 한국어 카드 태그 →
    # 프로필 영상에 걸린 추천 태그(media_tag) 순으로 처음 비어 있지 않은 것.
    tags: list[str] = []


class ExploreResponse(BaseModel):
    characters: list[ExploreCharacter]
    next_cursor: Optional[str] = None


class SwipeRequest(BaseModel):
    """탐색 스와이프 기록. action: 'defer'(보류·다시 볼래요) | 'reject'(거부)."""

    action: str = Field(pattern="^(defer|reject)$")


class SwipeResponse(BaseModel):
    character_id: int
    action: str
