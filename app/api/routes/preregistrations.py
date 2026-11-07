"""앱 출시 알림 사전신청.

로그인 없이 받는다. 랜딩을 구경하던 사람이 계정을 만들기 전에 남기는 연락처다.
보너스 크레딧은 여기서 주지 않는다 — 신청한 번호로 본인인증을 마쳤을 때 준다
(`services.preregistration_bonus`).
"""

from fastapi import APIRouter, BackgroundTasks, Depends, status
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_clients, get_optional_member_id
from app.clients import ExternalClients
from app.config import Settings, get_settings
from app.db.session import get_db
from app.models.system.preregistration import Preregistration
from app.services import app_settings
from app.services.preregistration_bonus import normalize_phone, promised_credits
from app.services.preregistration_errors import (
    PreregistrationClosed,
    PrivacyConsentRequired,
    UnknownPreregistrationSource,
)
from app.services.preregistration_notify import notify_preregistration

router = APIRouter(prefix="/api/v1", tags=["preregistration"])

SOURCE_WEB_BANNER = "web_banner"
_SOURCES = {SOURCE_WEB_BANNER}


class PreregistrationRequest(BaseModel):
    contact: str = Field(min_length=1, max_length=200)
    privacy_agreed: bool
    marketing_agreed: bool = False
    source: str = SOURCE_WEB_BANNER
    locale: str | None = Field(default=None, max_length=10)

    @field_validator("contact")
    @classmethod
    def _trimmed(cls, value: str) -> str:
        value = " ".join(value.split())
        if len(value) < 3:
            raise ValueError("contact is too short")
        return value


class PreregistrationResponse(BaseModel):
    id: int
    already_registered: bool
    #: 지금 약속하는 보너스 수량. 0 이면 보너스가 없다.
    bonus_credits: int = 0
    #: 적은 연락처가 휴대폰 번호라 그 번호로 본인인증하면 보너스를 받을 수 있는가.
    bonus_eligible: bool = False


@router.post(
    "/preregistrations",
    response_model=PreregistrationResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_preregistration(
    body: PreregistrationRequest,
    background: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
    member_id: int | None = Depends(get_optional_member_id),
    settings: Settings = Depends(get_settings),
    clients: ExternalClients = Depends(get_clients),
) -> PreregistrationResponse:
    if not await app_settings.get(db, app_settings.PREREGISTER_OFFER_ENABLED):
        raise PreregistrationClosed()
    if not body.privacy_agreed:
        raise PrivacyConsentRequired()
    if body.source not in _SOURCES:
        raise UnknownPreregistrationSource()
    promised = await promised_credits(db)
    phone = normalize_phone(body.contact)
    eligible = phone is not None and promised > 0

    # 같은 연락처를 두 번 적어도 한 줄만 남긴다. 버튼을 연달아 누르거나 다시 와서
    # 같은 주소를 적는 일이 흔하다.
    existing = await db.scalar(
        select(Preregistration)
        .where(Preregistration.contact == body.contact)
        .order_by(Preregistration.id)
        .limit(1)
    )
    if existing is not None:
        if body.marketing_agreed and not existing.marketing_agreed:
            existing.marketing_agreed = True
        if member_id is not None and existing.member_id is None:
            existing.member_id = member_id
        await db.commit()
        return PreregistrationResponse(
            id=existing.id,
            already_registered=True,
            bonus_credits=promised,
            bonus_eligible=eligible,
        )

    row = Preregistration(
        contact=body.contact,
        contact_phone=phone,
        member_id=member_id,
        source=body.source,
        locale=body.locale,
        privacy_agreed=True,
        marketing_agreed=body.marketing_agreed,
    )
    db.add(row)
    await db.flush()
    registration_id = row.id
    contact, marketing_agreed = row.contact, row.marketing_agreed
    await db.commit()

    # 응답을 보낸 뒤에 알린다. 알림 채널이 느리거나 죽어 있어도 신청은 기다리지 않는다.
    # 같은 연락처의 재신청은 위에서 돌아가므로 새 신청만 여기 온다.
    if settings.preregister_notify_webhook_url.strip():
        total = await db.scalar(select(func.count()).select_from(Preregistration)) or 0
        background.add_task(
            notify_preregistration,
            settings.preregister_notify_webhook_url,
            http=clients.preregistration_http,
            registration_id=registration_id,
            contact=contact,
            marketing_agreed=marketing_agreed,
            total=total,
        )
    return PreregistrationResponse(
        id=registration_id,
        already_registered=False,
        bonus_credits=promised,
        bonus_eligible=eligible,
    )
