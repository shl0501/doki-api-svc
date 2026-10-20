from datetime import datetime
from typing import Optional

from pydantic import BaseModel, Field


class ShortsItem(BaseModel):
    id: int
    character_id: int
    character_name: Optional[str]
    handle: Optional[str]
    audience_rating: str = "ALL"
    # 하단 작성자 아바타용. 없으면 클라이언트가 기본 아트로 떨어진다.
    profile_photo_url: Optional[str] = None
    caption: Optional[str]
    sound: Optional[str]
    media_id: int
    # "video" 또는 "image". 사진 게시글도 쇼츠로 나가므로 클라이언트가 재생기를 쓸지
    # 그림 한 장을 그릴지 이 값으로 가른다 — 사진을 재생기에 넣으면 검은 화면만 뜬다.
    # 예전 클라이언트를 위해 기본값은 video 다.
    media_type: str = "video"
    # 재생 URL. media_id만으로는 클라이언트가 파일 위치를 알 수 없어 재생이 되지 않는다.
    # 사진이면 그 사진의 주소가 그대로 들어온다.
    video_url: Optional[str] = None
    # 목록·그리드용 정지 이미지. 없으면 클라이언트가 영상 첫 프레임으로 떨어진다.
    thumbnail_url: Optional[str] = None
    # 화질 변형 {이름: URL}. 회선에 따라 클라이언트가 고른다.
    variants: dict[str, str] = Field(default_factory=dict)
    # 원본 크기. 목록을 원본 비율대로 놓는 데 쓴다. 모르면 null 이고,
    # 그때는 클라이언트가 세로 기본값으로 자리를 잡는다.
    width: Optional[int] = None
    height: Optional[int] = None
    like_count: int
    comment_count: int
    liked: bool
    # 유료 컨텐츠 표시. 권한이 없으면 서버가 video_url/variants를 내려주지 않는다.
    is_paid: bool = False
    locked: bool = False
    unlocked: bool = True
    product_id: Optional[int] = None
    price_version: Optional[int] = None
    # 실제 차감 기준은 product.credit_price다. unlock_cost는 호환 응답이다.
    unlock_cost: Optional[int] = None
    # 올린 시각. 프로필에서 게시글과 숏츠를 한 줄로 섞어 세우는 데 쓴다.
    created_at: Optional[datetime] = None
    # 성인 잠금 사유. ADULT 편을 이 회원이 아직 못 열면 `identity_verification_required`·
    # `adult_required` 등이고 video_url·variants 는 비어 오며 thumbnail_url 은 흐린 사본이다.
    # 유료 잠금(`locked`)과 별개다. 열려 있으면 null.
    lock_reason: Optional[str] = None


class ShortsCreateResponse(BaseModel):
    id: int
    character_id: int
    media_id: int
    caption: Optional[str] = None
    sound: Optional[str] = None
    video_url: Optional[str] = None
    thumbnail_url: Optional[str] = None


class ShortsListResponse(BaseModel):
    shorts: list[ShortsItem]
    next_cursor: Optional[str] = None
    #: 게스트라 여기까지만 보여 준 것. 앱은 목록 끝에서 가입 화면을 띄운다.
    #: 로그인한 회원에게는 항상 false 이므로 예전 클라이언트는 이 값을 무시하면 된다.
    guest_limited: bool = False


class LikeResponse(BaseModel):
    liked: bool
    like_count: int
