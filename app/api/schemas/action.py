from typing import Literal, Optional

from pydantic import BaseModel


class CharacterActionItem(BaseModel):
    """캐릭터 고유 행동 1개. 통화 화면에서 버튼으로 노출된다(ADR-0013)."""

    id: int
    label: str
    icon: Optional[str] = None
    description: Optional[str] = None
    sort_order: Optional[int] = None
    is_active: bool = True
    # 잠긴 유료·성인 영상은 원본 URL을 절대 보내지 않는다.
    url: Optional[str] = None
    asset_id: Optional[str] = None
    clip_key: Optional[str] = None
    asset_ref: Optional[str] = None
    # 클라이언트 호환 이름. action_category와 같은 값이다.
    category: Optional[str] = None
    access_tier: str = "free"
    audience_rating: str = "ALL"
    action_category: Optional[str] = None
    locked: bool = False
    lock_reason: Optional[
        Literal[
            "identity_verification_required",
            "adult_required",
            "purchase_required",
            "platform_restricted",
            # 해외 접속(2026-10-07): 18세 이상 자기 신고 필요 · 이 지역에서는 불가.
            "self_declaration_required",
            "region_restricted",
            # 2026-10-21: 여자친구 전에는 특별행동이 전부 잠긴다.
            "girlfriend_required",
        ]
    ] = None
    owned: bool = False
    credit_price: Optional[int] = None


class SpecialClipPurchaseRequest(BaseModel):
    expected_credit_price: int


class SpecialClipPurchaseResponse(BaseModel):
    #: 해외 접속자 무료로 연 경우 0 이다 — "0 = 기록 없는 무료". null 이 아닌 이유: iOS 가
    #: 비선택 Int 로 디코딩한다(CallActionAPI.swift). 실제 행 id 는 1 부터다.
    entitlement_id: int
    asset_ref: str
    credit_price: int
    spent_paid_credit: int
    spent_free_credit: int
    balance: int
    paid_credit: int
    free_credit: int
    already_purchased: bool
    url: str
    locked: bool = False
    owned: bool = True


class CharacterActionListResponse(BaseModel):
    character_id: int
    actions: list[CharacterActionItem]
    count: int
    #: 이 회원이 이 캐릭터의 여자친구인가(서버 관계 단계).
    girlfriend: bool = False
    #: 시트 전체 잠금. 여자친구 전이면 `girlfriend_required` — 앱은 시트를 큰 잠금으로 덮는다.
    locked_reason: Optional[Literal["girlfriend_required"]] = None
