from datetime import datetime
from typing import Optional

from pydantic import BaseModel

from app.api.schemas.shorts import LikeResponse  # 재사용

__all__ = ["GalleryItem", "GalleryListResponse", "LikeResponse"]


class GalleryItem(BaseModel):
    id: int
    caption: Optional[str]
    media_ids: list[int]
    # 클라이언트가 바로 그릴 수 있게 URL도 함께 준다(content_order 순).
    media_urls: list[str] = []
    # media_urls 와 같은 순서의 타입("image" | "video"). 게시글에 사진과 영상이 섞이는데
    # 이게 없으면 클라이언트가 전부 이미지로 그려서 영상이 빈칸으로 남는다.
    media_types: list[str] = []
    # 그리드용 축소본. 상세(전체화면)는 media_urls 의 원본을 쓴다.
    thumb_urls: list[str] = []
    like_count: int
    liked: bool
    # 유료 컨텐츠 표시. 게시글 단위다(한 칸 전체가 유료거나 무료거나).
    is_paid: bool = False
    # 해금 값(크레딧). 무료면 null.
    unlock_cost: Optional[int] = None
    # 올린 시각. 프로필에서 게시글과 숏츠를 한 줄로 섞어 세우는 데 쓴다.
    created_at: Optional[datetime] = None
    # 이 글의 이용 등급(글 자체나 캐릭터가 ADULT 면 ADULT). 웹이 이걸 보고 흐림과 성인인증
    # 안내를 그린다. ADULT 인데 인증 성인이 아니면 media_urls 는 비어 온다(미리보기만 온다).
    audience_rating: str = "ALL"
    # 어느 탭의 글인가. "girlfriend" 면 프로필의 "너에게만" 탭이다 — 같은 미디어의 숏츠가
    # 유료일 때다. 그 탭은 여자친구 단계가 되어야 열리고, 안의 글은 각각 크레딧으로 산다.
    visibility: str = "public"
    # 지금 이 회원에게 잠겨 있는가. 잠겨 있으면 media_urls 가 비어 오고 thumb_urls 는 흐린
    # 사본(thumb_blur)만 온다 — 여자친구 전이라도 무엇이 있는지는 보이게(원본은 안 준다).
    locked: bool = False
    # 사려면 필요한 값. 숏츠와 같은 상품이다 — POST /products/{product_id}/purchase 로 사면
    # 숏츠와 게시글이 함께 열린다.
    shorts_id: Optional[int] = None
    product_id: Optional[int] = None
    price_version: Optional[int] = None
    # 성인 잠금 사유(쇼츠의 `lock_reason` 과 같다). 유료·여자친구 잠금(`locked`)과 별개다.
    lock_reason: Optional[str] = None


class GalleryListResponse(BaseModel):
    items: list[GalleryItem]
    next_cursor: Optional[str] = None
