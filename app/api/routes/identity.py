"""휴대폰 본인인증(KCP) 라우트.

## 왜 결제와 채널이 다른가

결제는 KG이니시스, 본인인증은 KCP 다. 포트원에서 둘은 **별개의 채널**이고 계약도
따로 간다. 그래서 설정도 라우트도 따로 두고, 본인인증 계약이 늦어도 결제는 열 수
있게 했다 — `PORTONE_IDENTITY_CHANNEL_KEY` 가 비면 이 라우트만 503 이다.

처음 설계는 다날이었으나 KCP 로 확정했다(ADR-0021 참고). 포트원이 PG 를 추상화하므로
이 코드에 PG 고유 분기는 없다 — 채널 키가 어느 PG 를 가리키는지가 전부다.

## 이 인증이 성인인증이다

`PAYMENT_ADULT_REQUIRED` 가 켜지면 결제 라우트가 이 인증 결과(연 나이 성인 판정)를
요구한다. 판정 자체는 `services.identity` 에 있다.
"""

from __future__ import annotations

import logging

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_required_member_id
from app.api.schemas.identity import (
    IdentityConfigResponse,
    IdentityConfirmRequest,
    IdentityStatusResponse,
)
from app.config import get_settings
from app.db.session import get_db
from app.models.member.member_identity import MemberIdentity
from app.services.content_access import adult_gate
from app.services.identity import (
    IdentityAlreadyClaimed,
    IdentityVerificationFailed,
    confirm_verification,
    get_identity,
    is_adult,
)
from app.services.payment.portone.client import PortOneClient
from app.services.payment.portone.errors import PortOneApiError, PortOneTransportError
from app.services.viewer_region import current_viewer_region

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1/identity", tags=["identity"])


def get_identity_client(request: Request) -> PortOneClient:
    settings = get_settings()
    if not settings.portone_identity_enabled:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="본인인증이 설정되지 않았습니다.",
        )
    client: httpx.AsyncClient | None = getattr(request.app.state, "portone_http", None)
    return PortOneClient(settings, client)


def _status(identity: MemberIdentity | None) -> IdentityStatusResponse:
    return IdentityStatusResponse(
        verified=identity is not None and identity.verified_at is not None,
        is_adult=is_adult(identity),
        birth_date=identity.birth_date if identity else None,
        gender=identity.gender if identity else None,
        verified_at=identity.verified_at if identity else None,
    )


@router.get("/config", response_model=IdentityConfigResponse)
async def identity_config(
    _member_id: int = Depends(get_required_member_id),
    client: PortOneClient = Depends(get_identity_client),
):
    """본인인증창을 띄우는 데 필요한 값. 시크릿은 내려보내지 않는다."""
    settings = get_settings()
    return IdentityConfigResponse(
        store_id=client.store_id,
        channel_key=settings.portone_identity_channel_key.strip(),
    )


@router.get("/me", response_model=IdentityStatusResponse)
async def my_identity(
    db: AsyncSession = Depends(get_db),
    member_id: int = Depends(get_required_member_id),
):
    """인증하지 않은 회원도 200 을 받는다 — `verified: false` 가 답이다.

    `adult_gate` 는 접속 지역까지 본 성인 잠금 안내다(해외 자기 신고 2026-10-07).
    """
    response = _status(await get_identity(db, member_id))
    response.adult_gate = await adult_gate(db, member_id)
    response.viewer_country = current_viewer_region().country
    return response


@router.post("/verify", response_model=IdentityStatusResponse)
async def verify(
    body: IdentityConfirmRequest,
    db: AsyncSession = Depends(get_db),
    member_id: int = Depends(get_required_member_id),
    client: PortOneClient = Depends(get_identity_client),
):
    """인증창이 끝난 뒤 클라이언트가 부르는 자리.

    클라이언트가 주는 것은 인증 건 id 하나뿐이고, 결과는 포트원에 직접 물어 읽는다.
    """
    try:
        identity = await confirm_verification(
            db,
            client,
            member_id=member_id,
            identity_verification_id=body.identity_verification_id,
        )
    except IdentityAlreadyClaimed:
        raise HTTPException(status_code=409, detail="이미 사용된 인증입니다.")
    except IdentityVerificationFailed as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except PortOneApiError:
        # 우리 상점의 인증 건이 아니거나 없는 id 다. 자세히 알려 줄 것이 없다.
        raise HTTPException(status_code=400, detail="본인인증 정보를 확인하지 못했습니다.")
    except PortOneTransportError:
        raise HTTPException(status_code=502, detail="인증사와 통신하지 못했습니다.")
    response = _status(identity)
    response.preregister_bonus_credits = getattr(identity, "preregister_bonus_granted", 0) or 0
    return response
