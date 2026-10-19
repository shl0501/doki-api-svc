"""휴대폰 본인인증 API 의 요청·응답 모양.

클라이언트가 보내는 것은 **인증 건 id 하나뿐**이다. 이름·생년월일·성인 여부를
같이 받으면 그 값을 고쳐 보내는 것만으로 미성년자가 성인이 되므로, 받지 않는다.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Literal, Optional

from pydantic import BaseModel, Field


class IdentityConfigResponse(BaseModel):
    """본인인증창을 띄우는 데 필요한 값. 포트원 SDK 인자 이름과 맞춰 두었다."""

    store_id: str
    channel_key: str


class IdentityConfirmRequest(BaseModel):
    identity_verification_id: str = Field(min_length=1, max_length=255)


class IdentityStatusResponse(BaseModel):
    verified: bool
    #: 연 나이 기준(청소년보호법). 서버가 계산해서 내려 준다 — 클라이언트가
    #: 생년월일로 다시 계산하면 기준이 갈린다.
    is_adult: bool
    birth_date: Optional[date]
    gender: Optional[str]
    verified_at: Optional[datetime]
    #: 이번 인증으로 받은 사전신청 보너스 크레딧. 받지 않았으면 0.
    preregister_bonus_credits: int = 0
    #: 이 요청(접속 지역 포함)에서 성인 잠금 위에 그릴 안내. None 이면 성인 콘텐츠가 열려 있다.
    #: identity=본인인증 · self_declare=해외 "18세 이상" 확인 · blocked=이 지역 불가.
    #: 플랫폼 축(앱은 성인 콘텐츠를 받지 않는다)은 반영하지 않는다.
    adult_gate: Optional[Literal["identity", "self_declare", "blocked", "underage"]] = "identity"
    #: 접속 국가(ISO 3166-1 alpha-2). CloudFront 헤더가 없으면 KR.
    viewer_country: str = "KR"
