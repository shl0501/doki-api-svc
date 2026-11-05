"""KST 하루 통화 이용권. 통화 → 회원 이용권 → 지갑 순으로 잠그며 호출자가 commit한다.

기존 1분 선불 계약에 맞춰 최대 60초씩 예약한다. 끊거나 화면을 떠나면 새 예약은 없다.
구독 검증/갱신 처리는 별도 경계이며 이 모듈은 결제를 신뢰하거나 회원에게 권한을 주지 않는다.
"""
from dataclasses import dataclass
from datetime import datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.errors import Conflict, DomainError
from app.models.credit.call_allowance import CallAllowanceDebit, CallCreditConsent, MemberCallAllowance, MessageAllowanceDebit

KST = ZoneInfo("Asia/Seoul")

CREDIT_CONSENT_MESSAGE = "무료 통화 시간이 없습니다. 크레딧으로 계속할지 선택해 주세요."


class CallAllowanceBoundary(Conflict):
    """이용권 경계의 마지막 1초 미만이다 — 크레딧 분 과금으로 넘어가지 않는다. 409 `{code, retry_at}`."""

    code = "CALL_ALLOWANCE_BOUNDARY"
    detail_form = "object"

    def __init__(self, retry_at: str) -> None:
        super().__init__(extra={"retry_at": retry_at})


class CallPriceChanged(Conflict):
    """동의한 분당 가격이 지금 가격과 다르다. 409 `{code, per_minute}`."""

    code = "PRICE_CHANGED"
    detail_form = "object"

    def __init__(self, per_minute: int) -> None:
        super().__init__(extra={"per_minute": per_minute})


class CallCreditConsentRequired(DomainError):
    """무료 통화 시간이 없어 크레딧으로 이어갈지 동의가 필요하다. 402 `{code, per_minute, message}`."""

    status_code = 402
    code = "CALL_CREDIT_CONSENT_REQUIRED"
    detail_form = "object"
    default_message = CREDIT_CONSENT_MESSAGE

    def __init__(self, per_minute: int) -> None:
        # 옛 detail 의 칸 순서(code, per_minute, message)를 지킨다.
        super().__init__(extra={"per_minute": per_minute, "message": CREDIT_CONSENT_MESSAGE})


class MessageAllowanceOwnerMismatch(Conflict):
    """같은 메시지 키가 다른 회원의 이용권 차감에 묶여 있다. 409 `{code}`."""

    code = "MESSAGE_ALLOWANCE_OWNER_MISMATCH"
    detail_form = "object"


def aware(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def next_reset(now: datetime) -> datetime:
    day = aware(now).astimezone(KST).date() + timedelta(days=1)
    return datetime.combine(day, time.min, KST).astimezone(timezone.utc)


@dataclass(frozen=True)
class AllowanceStatus:
    active: bool
    plan_code: str | None
    daily_seconds: int
    remaining_seconds: int
    resets_at: datetime
    valid_until: datetime | None


async def entitlement(db: AsyncSession, member_id: int, *, lock: bool = False) -> MemberCallAllowance | None:
    stmt = select(MemberCallAllowance).where(MemberCallAllowance.member_id == member_id)
    if lock:
        stmt = stmt.with_for_update().execution_options(populate_existing=True)
    return await db.scalar(stmt)


async def view(db: AsyncSession, member_id: int, now: datetime, row: MemberCallAllowance | None) -> AllowanceStatus:
    now = aware(now)
    active = row is not None and row.revoked_at is None and aware(row.valid_from) <= now < aware(row.valid_until)
    used = 0
    if active:
        used = int(await db.scalar(select(func.coalesce(func.sum(CallAllowanceDebit.seconds), 0)).where(
            CallAllowanceDebit.member_id == member_id,
            CallAllowanceDebit.usage_day == now.astimezone(KST).date(),
        )) or 0)
    daily = row.daily_seconds if active else 0
    return AllowanceStatus(
        active=active, plan_code=row.plan_code if row else None,
        daily_seconds=daily, remaining_seconds=max(0, daily - used),
        resets_at=next_reset(now), valid_until=aware(row.valid_until) if row else None,
    )


async def reserve(db: AsyncSession, *, member_id: int, call_id: int, now: datetime,
                  row: MemberCallAllowance, snapshot: AllowanceStatus) -> datetime | None:
    """호출자는 통화와 회원 이용권 행을 잠근 상태여야 한다. 크레딧 원장은 건드리지 않는다."""
    if not snapshot.active or snapshot.remaining_seconds <= 0:
        return None
    now = aware(now)
    seconds = min(60, snapshot.remaining_seconds,
                  int((snapshot.resets_at - now).total_seconds()),
                  int((aware(row.valid_until) - now).total_seconds()))
    if seconds <= 0:
        # 경계의 마지막 1초 미만에 크레딧 분 과금으로 넘어가지 않는다.
        raise CallAllowanceBoundary(min(snapshot.resets_at, aware(row.valid_until)).isoformat())
    until = now + timedelta(seconds=seconds)
    db.add(CallAllowanceDebit(member_id=member_id, call_id=call_id,
                             period_reference=row.period_reference,
                             usage_day=now.astimezone(KST).date(), seconds=seconds,
                             reserved_from=now, reserved_until=until))
    await db.flush()
    return until


async def require_credit_consent(db: AsyncSession, *, call_id: int, price: int,
                                 accepted_price: int | None, now: datetime) -> None:
    if accepted_price is not None and accepted_price != price:
        raise CallPriceChanged(price)
    consent = await db.get(CallCreditConsent, call_id)
    if accepted_price == price:
        if consent is None:
            consent = CallCreditConsent(call_id=call_id, per_minute=price, accepted_at=now)
            db.add(consent)
        else:
            consent.per_minute, consent.accepted_at = price, now
        await db.flush()
    if consent is None or consent.per_minute != price:
        raise CallCreditConsentRequired(price)


async def reserve_message(db: AsyncSession, *, member_id: int, key: str, now: datetime | None = None) -> bool:
    now = aware(now or datetime.now(timezone.utc))
    row = await entitlement(db, member_id, lock=True)
    if row is None:
        return False
    prior = await db.get(MessageAllowanceDebit, key)
    if prior is not None:
        if prior.member_id != member_id:
            raise MessageAllowanceOwnerMismatch()
        # A refunded turn must not resurrect or charge on retry.
        return True
    if row.revoked_at is not None or not aware(row.valid_from) <= now < aware(row.valid_until):
        return False
    day = now.astimezone(KST).date()
    used = await db.scalar(select(func.count()).select_from(MessageAllowanceDebit).where(
        MessageAllowanceDebit.member_id == member_id, MessageAllowanceDebit.usage_day == day,
        MessageAllowanceDebit.refunded.is_(False),
    ))
    if int(used or 0) >= row.daily_messages:
        return False
    db.add(MessageAllowanceDebit(key=key, member_id=member_id, usage_day=day, refunded=False))
    await db.flush()
    return True


async def refund_message_allowance(db: AsyncSession, *, key: str, member_id: int | None = None) -> bool:
    debit = await db.get(MessageAllowanceDebit, key)
    if debit is None or (member_id is not None and debit.member_id != member_id):
        return False
    await entitlement(db, debit.member_id, lock=True)
    debit = await db.scalar(select(MessageAllowanceDebit).where(MessageAllowanceDebit.key == key)
                            .with_for_update().execution_options(populate_existing=True))
    if debit is not None:
        debit.refunded = True
        await db.flush()
    return True
