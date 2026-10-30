"""사전신청 보너스 크레딧.

화면에 "이 번호로 본인인증하면 N 크레딧을 드려요"라고 적는다. 적은 대로 줘야 하고, 한 사람이
두 번 받으면 안 된다.

조건은 둘이다. 사전신청 때 휴대폰 번호를 적었고, 나중에 **그 번호로 본인인증**을 마쳤다.
번호를 적는 것만으로 주지 않는 이유는 남의 번호를 적어 남의 보너스를 가져갈 수 있어서다.
본인인증은 그 번호의 주인이 맞는지 통신사가 확인해 준다.

번호는 본인인증 결과에서 잠깐 읽고 저장하지 않는다(`member_identity` 는 번호를 두지 않는다).
"""

from __future__ import annotations

import logging
import re
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.member.member import Member
from app.models.system.preregistration import Preregistration
from app.services import app_settings
from app.services.credit import grant_credits

logger = logging.getLogger(__name__)

TX_BONUS = "보너스"
REASON = "앱 사전신청 보너스"
REFERENCE_TYPE = "preregistration"
#: 회원마다 하나. `credit_history` 의 (member_id, idempotency_key) 유일 제약이 마지막 방어선이다.
IDEMPOTENCY_KEY = "preregister-bonus"

_KR_MOBILE = re.compile(r"^01[016789]\d{7,8}$")


def normalize_phone(raw: str | None) -> str | None:
    """국내 휴대폰 번호면 숫자만 남겨 돌려준다. 아니면 None.

    `+82 10-1234-5678` 처럼 국가번호를 붙여 적어도 같은 번호로 본다.
    """
    if not raw:
        return None
    digits = re.sub(r"\D", "", raw)
    if digits.startswith("82") and len(digits) in (11, 12):
        digits = "0" + digits[2:]
    return digits if _KR_MOBILE.match(digits) else None


async def promised_credits(db: AsyncSession) -> int:
    return await app_settings.get(db, app_settings.PREREGISTER_BONUS_CREDITS)


async def grant_for_verified_phone(
    db: AsyncSession, *, member_id: int, verified_phone: str | None
) -> int:
    """본인인증을 마친 회원에게, 그 번호로 한 사전신청이 있으면 보너스를 준다.

    돌려주는 값은 이번에 준 크레딧이다. 주지 않았으면 0. 커밋은 부른 쪽이 한다.
    본인인증 자체를 막지 않도록, 보너스를 줄 수 없는 경우는 전부 0 으로 끝낸다. 설정 행이
    없거나 틀려서 못 준 경우만 오류 로그를 남긴다 — 행을 고친 뒤 다시 인증하면 받는다.
    """
    phone = normalize_phone(verified_phone)
    if phone is None:
        return 0
    status = await db.scalar(select(Member.status).where(Member.id == member_id))
    if status is None or status == "guest":
        return 0
    try:
        amount = await app_settings.read_in_transaction(
            db, app_settings.PREREGISTER_BONUS_CREDITS
        )
    except app_settings.AppSettingError:
        logger.error(
            "promo.preregister.bonus_credits is unavailable; preregister bonus skipped member=%s",
            member_id,
        )
        return 0
    if amount <= 0:
        return 0
    # 이 회원이 이미 받았으면 다른 번호의 신청으로 또 받지 못한다.
    already = await db.scalar(
        select(Preregistration.id).where(Preregistration.bonus_member_id == member_id)
    )
    if already is not None:
        return 0

    # 같은 번호로 여러 번 신청했어도 한 번만 준다. 가장 먼저 한 신청에 붙인다.
    registration = await db.scalar(
        select(Preregistration)
        .where(
            Preregistration.contact_phone == phone,
            Preregistration.bonus_granted_at.is_(None),
        )
        .order_by(Preregistration.id)
        .limit(1)
        .with_for_update()
    )
    if registration is None:
        return 0
    others = await db.scalar(
        select(Preregistration.id).where(
            Preregistration.contact_phone == phone,
            Preregistration.bonus_granted_at.is_not(None),
        )
    )
    if others is not None:
        return 0

    try:
        expire_days = await app_settings.read_in_transaction(
            db, app_settings.CREDIT_BONUS_EXPIRE_DAYS
        )
    except app_settings.AppSettingError:
        # 기한을 지어내 무기한으로 주지 않는다. 로그를 보고 행을 고친다.
        logger.error(
            "credit.bonus_expire_days is unavailable; preregister bonus skipped member=%s",
            member_id,
        )
        return 0
    try:
        async with db.begin_nested():
            await grant_credits(
                db,
                member_id=member_id,
                paid=0,
                bonus=amount,
                transaction_type=TX_BONUS,
                bonus_expire_days=expire_days,
                reason=REASON,
                reference_type=REFERENCE_TYPE,
                reference_id=registration.id,
                idempotency_key=IDEMPOTENCY_KEY,
            )
            registration.bonus_credits = amount
            registration.bonus_member_id = member_id
            registration.bonus_granted_at = datetime.now(timezone.utc)
            if registration.member_id is None:
                registration.member_id = member_id
            await db.flush()
    except IntegrityError:
        # 같은 회원의 두 인증이 겹쳤다. 먼저 끝난 쪽이 이미 줬다.
        return 0
    return amount
