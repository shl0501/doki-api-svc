"""가입 보너스 — 소셜 로그인으로 새 회원이 생길 때 한 번 주는 무상 크레딧(2026-10-21, 마이그레이션 147).

수량은 `app_config.promo.signup_bonus_credits` 이고 0 이면 주지 않는다. 행이 없거나 값이 틀려도
주지 않는다(계약의 "서버 기본값 0"). 유효기간은 다른 무상 크레딧과 같은
`credit.bonus_expire_days` 다.

부르는 자리는 `get_or_create_social_member` 가 `is_new` 를 돌려준 로그인 하나다. 게스트 세션과
기존 회원의 재로그인은 오지 않는다. 회원마다 한 번 — 원장의 `(member_id, idempotency_key)` 유일
제약과 `grant_credits` 의 키 재확인이 함께 막는다.

보너스를 못 줘도 로그인은 성공해야 한다. 그래서 설정 오류는 로그만 남기고 0 을 낸다.
커밋은 부른 쪽(로그인)이 회원 행과 함께 한다.
"""

from __future__ import annotations

import logging

from sqlalchemy.ext.asyncio import AsyncSession

from app.services import app_settings
from app.services.credit.ledger import grant_credits

logger = logging.getLogger(__name__)

TX_BONUS = "보너스"
REASON = "회원가입 보너스"
REFERENCE_TYPE = "signup"
IDEMPOTENCY_KEY = "signup-bonus"


async def grant_signup_bonus(db: AsyncSession, *, member_id: int) -> int:
    """이번에 준 크레딧을 낸다. 주지 않았으면 0."""
    try:
        amount = await app_settings.read_in_transaction(db, app_settings.SIGNUP_BONUS_CREDITS)
    except app_settings.AppSettingError:
        logger.warning("promo.signup_bonus_credits is unavailable; no signup bonus")
        return 0
    if amount <= 0:
        return 0
    try:
        expire_days = await app_settings.read_in_transaction(
            db, app_settings.CREDIT_BONUS_EXPIRE_DAYS
        )
    except app_settings.AppSettingError:
        # 기한을 지어내 무기한으로 주지 않는다. 로그를 보고 행을 고친다.
        logger.error("credit.bonus_expire_days is unavailable; signup bonus skipped member=%s", member_id)
        return 0
    await grant_credits(
        db,
        member_id=member_id,
        paid=0,
        bonus=amount,
        transaction_type=TX_BONUS,
        bonus_expire_days=expire_days,
        reason=REASON,
        reference_type=REFERENCE_TYPE,
        idempotency_key=IDEMPOTENCY_KEY,
    )
    return amount
