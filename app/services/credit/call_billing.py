"""통화 크레딧 — 스테이지 도전 값과 여자친구 통화의 분 과금(2026-10-21, 마이그레이션 147).

두 가지를 받는다.

- **스테이지 도전**: 새 통화 행을 만들 때, 그 판이 게이트 챕터(턴 예산 있음)면
  `price.call_credit_cost` 를 한 번 받는다(키 `call:{id}:start`). 이어하기는 받지 않는다.
  통화를 거는 순간 스테이지 도전이 시작되므로, 그 판에서 답을 받았는지(연결)와 상관없이
  돌려주지 않는다(2026-10-29).
- **여자친구 통화**: 관계 단계가 여자친구 이상이고 챕터에 턴 예산이 없는(FREE_CHAT) 통화는
  1분씩 **앞으로** 산다. `billed_until` 전이면 이미 낸 시간이라 통과하고, 지났으면 다음 1분을
  산다(키 `call:{id}:min:{n}`, n = 지금까지 산 분 + 1). 사는 시점은 통화 시작·이어하기, 턴 접수
  (메시지·오프닝·reaction) 직전, 앱의 `POST /calls/{id}/tick` 이다. 화면을 떠나 있는 동안에는
  아무도 부르지 않으므로 빠져나가지 않는다.

게스트와 해외 무료(`services.pricing.viewer_pays_nothing`) 접속자는 내지 않는다. 가격 행이 없거나
값이 틀리면 0(받지 않음)으로 읽는다 — 계약이 "서버 기본값 0" 이고, 0 은 돈을 잘못 받는 실패가
아니다.

## 동시성

tick 과 턴이 같은 분을 동시에 사려 들 수 있다. 통화 행을 잠그고(`FOR UPDATE`) 다시 읽은 뒤
판정한다 — 뒤에 온 쪽은 앞쪽이 늘린 `billed_until` 을 보고 그냥 통과한다. 원장의
`(member_id, idempotency_key)` 유일 제약이 마지막 방어선이다. 잠금 순서는 통화 → 지갑이다
(통화 시작은 pair → 통화 → 지갑). 지갑을 먼저 잡고 통화를 잡는 경로는 없다.

커밋은 부른 쪽이 한다. 새 통화의 도전 값은 통화 행과 한 트랜잭션이라, 돈이 모자라면 통화도 남지
않는다.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.models.character.character_stage import CharacterStage
from app.models.chatting.video_chatting import VideoChatting, VideoChattingStatus
from app.models.credit.credit_history import CreditHistory
from app.models.credit.call_allowance import CallAllowanceDebit
from app.services.credit import call_allowance
from app.services import app_settings
from app.services.character import relationship, stage_catalog
from app.services.credit.ledger import InsufficientCredit, spend_credits
from app.services.member import guest_limits
from app.services.pricing import viewer_pays_nothing

logger = logging.getLogger(__name__)

#: 한 번에 사는 시간.
MINUTE = timedelta(seconds=60)
REFERENCE_TYPE = "video_chatting"


class CallBillingError(Exception):
    """tick 이 가리키는 통화가 없거나(404) 이미 끝났다(409)."""

    def __init__(self, status_code: int, code: str) -> None:
        super().__init__(code)
        self.status_code = status_code
        self.code = code

    def http_error(self) -> HTTPException:
        return HTTPException(status_code=self.status_code, detail={"code": self.code})


@dataclass(frozen=True)
class CallBilling:
    """통화 응답의 `billing`, tick 응답의 알맹이.

    `per_minute` 0 은 "이 통화는 분 과금을 하지 않는다"(가격 0·게스트·해외 무료)이고 그때
    `billed_until` 은 None 이다. 앱은 `per_minute > 0` 일 때만 tick 을 예약한다.
    """

    per_minute: int
    billed_until: datetime | None
    billed_minutes: int
    funding_source: str = "credits"
    charged_credits: int = 0
    allowance_remaining_seconds: int = 0
    allowance_resets_at: datetime | None = None


def insufficient_credit_error(exc: InsufficientCredit) -> HTTPException:
    """402 본문. 구매·해금 경로(`routes/characters.py`)와 같은 모양이다."""
    return HTTPException(
        status_code=status.HTTP_402_PAYMENT_REQUIRED,
        detail={
            "code": "INSUFFICIENT_CREDIT",
            "message": "크레딧이 부족합니다.",
            "required": exc.required,
            "available": exc.available,
        },
    )


async def _price(db: AsyncSession, setting: app_settings.AppSetting[int]) -> int:
    """돈이 움직이는 자리라 캐시를 거치지 않고 읽는다. 행이 없거나 틀리면 0(받지 않음)."""
    try:
        return await app_settings.read_in_transaction(db, setting)
    except app_settings.AppSettingError:
        logger.warning("%s is unavailable; not charging calls", setting.key)
        return 0


async def _member_pays(db: AsyncSession, member_id: int) -> bool:
    """게스트(체험 횟수로 막는다)와 해외 무료 접속자는 통화에 크레딧을 내지 않는다."""
    if await guest_limits.is_guest(db, member_id):
        return False
    return not await viewer_pays_nothing(db)


async def _paid_already(db: AsyncSession, member_id: int, key: str) -> bool:
    return (
        await db.scalar(
            select(CreditHistory.id).where(
                CreditHistory.party_id == member_id,
                CreditHistory.idempotency_key == key,
            )
        )
    ) is not None


async def is_stage_challenge(
    db: AsyncSession, *, member_id: int, character_id: int
) -> bool:
    """지금 새 통화를 열면 게이트 챕터(턴 예산 있음)에 도전하는가.

    판별자는 턴 예산이다(`stage_catalog.stage_for_progress` 와 같은 기준). 카탈로그가 없는
    캐릭터는 도전할 챕터가 없으므로 받지 않는다.
    """
    stage = await relationship.get_stage(db, member_id=member_id, character_id=character_id)
    chapter = await stage_catalog.stage_for_progress(db, character_id, stage)
    return chapter is not None and chapter.turn_limit is not None


async def is_girlfriend_call(db: AsyncSession, call: VideoChatting) -> bool:
    """여자친구 통화인가 — 관계 단계가 여자친구 이상이고 그 판의 챕터에 턴 예산이 없다.

    판에 챕터가 묶였으면(`character_stage_id`, 세션이 열릴 때 박힌다) 그 챕터로 가른다. 게이트
    챕터에 도전하던 판은 도중에 단계가 올라도(마지막 턴에 합격) 여자친구 통화가 되지 않는다.
    아직 안 묶였으면 지금 진행 단계가 여는 챕터로 가른다 — 통화를 열 때 쓴 기준과 같다.
    """
    stage = await relationship.get_stage(
        db, member_id=call.member_id, character_id=call.character_id
    )
    if stage < relationship.GIRLFRIEND_STAGE:
        return False
    if call.character_stage_id is not None:
        chapter = await db.get(CharacterStage, call.character_stage_id)
    else:
        chapter = await stage_catalog.stage_for_progress(db, call.character_id, stage)
    return chapter is None or chapter.turn_limit is None


async def charge_call_start(
    db: AsyncSession, *, call: VideoChatting, member_id: int
) -> None:
    """새 통화의 스테이지 도전 값. 새 통화 행을 만든 트랜잭션 안에서 부른다.

    모자라면 `InsufficientCredit` — 부른 쪽이 롤백해 통화 행도 남기지 않는다.
    """
    if not await is_stage_challenge(db, member_id=member_id, character_id=call.character_id):
        return
    price = await _price(db, app_settings.CALL_CREDIT_COST)
    if price <= 0 or not await _member_pays(db, member_id):
        return
    key = f"call:{call.id}:start"
    if await _paid_already(db, member_id, key):
        return
    await spend_credits(
        db,
        member_id=member_id,
        amount=price,
        reason="스테이지 도전 통화",
        reference_type=REFERENCE_TYPE,
        reference_id=call.id,
        idempotency_key=key,
    )


async def _locked_call(db: AsyncSession, call_id: int) -> VideoChatting | None:
    return await db.scalar(
        select(VideoChatting)
        .where(VideoChatting.id == call_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )


def _aware(value: datetime | None) -> datetime | None:
    if value is None or value.tzinfo is not None:
        return value
    return value.replace(tzinfo=timezone.utc)


async def ensure_minute_paid(
    db: AsyncSession,
    *,
    call_id: int,
    member_id: int,
    now: datetime | None = None,
    accepted_credit_price: int | None = None,
) -> CallBilling | None:
    """이용권 확인. 여자친구 통화가 아니면 None.

    `billed_until` 전이면 통과, 지났으면 다음 1분을 산다. 모자라면 `InsufficientCredit` 이고
    통화 행은 바뀌지 않는다. 통화가 없거나 남의 것이면 404, 끝났으면 409 `CallBillingError`.
    """
    call = await _locked_call(db, call_id)
    if call is None or call.member_id != member_id:
        raise CallBillingError(status.HTTP_404_NOT_FOUND, "CALL_NOT_FOUND")
    if call.status != VideoChattingStatus.ACTIVE:
        raise CallBillingError(status.HTTP_409_CONFLICT, "CALL_NOT_ACTIVE")
    if not await is_girlfriend_call(db, call):
        return None
    minutes = int(call.billed_minutes or 0)
    price = await _price(db, app_settings.GIRLFRIEND_CALL_PER_MINUTE)
    if price <= 0 or not await _member_pays(db, member_id):
        return CallBilling(per_minute=0, billed_until=None, billed_minutes=minutes, funding_source="exempt")

    moment = call_allowance.aware(now or datetime.now(timezone.utc))
    # 캐릭터가 다른 동시 통화도 회원의 같은 이용권 행에서 직렬화한다.
    subscriptions_enabled = get_settings().subscription_allowance_enabled
    allowance = await call_allowance.entitlement(db, member_id, lock=True) if subscriptions_enabled else None
    snapshot = await call_allowance.view(db, member_id, moment, allowance)

    def result(until, *, source="credits", charged=0, remaining=None):
        return CallBilling(
            per_minute=price, billed_until=until, billed_minutes=int(call.billed_minutes or 0),
            funding_source=source, charged_credits=charged,
            allowance_remaining_seconds=snapshot.remaining_seconds if remaining is None else remaining,
            allowance_resets_at=snapshot.resets_at if allowance else None,
        )

    until = _aware(call.billed_until)
    if until is not None and moment < until:
        free_slot = await db.scalar(select(CallAllowanceDebit.id).where(
            CallAllowanceDebit.call_id == call.id,
            CallAllowanceDebit.reserved_until == until,
        )) if subscriptions_enabled else None
        if not free_slot or snapshot.active:
            return result(until, source="subscription" if free_slot else "credits")
        # 환불·회수된 구독으로 예약한 시간은 유료 통화 시간처럼 신뢰하지 않는다.

    if allowance is not None:
        free_until = await call_allowance.reserve(
            db, member_id=member_id, call_id=call.id, now=moment,
            row=allowance, snapshot=snapshot,
        )
        if free_until is not None:
            call.billed_until = free_until
            await db.flush()
            return result(free_until, source="subscription",
                          remaining=snapshot.remaining_seconds - int((free_until - moment).total_seconds()))
        # 현재/과거 구독 회원은 매 통화마다 명시적으로 동의해야 크레딧으로 전환된다.
        # 갱신이 끊겼다고 조용히 기존 자동 차감 경로로 돌아가지 않는다.
        await call_allowance.require_credit_consent(
            db, call_id=call.id, price=price, accepted_price=accepted_credit_price, now=moment,
        )

    n = minutes + 1
    key = f"call:{call.id}:min:{n}"
    charged = 0
    if not await _paid_already(db, member_id, key):
        try:
            async with db.begin_nested():
                await spend_credits(
                    db,
                    member_id=member_id,
                    amount=price,
                    reason=f"여자친구 통화 {n}분째",
                    reference_type=REFERENCE_TYPE,
                    reference_id=call.id,
                    idempotency_key=key,
                    now=moment,
                )
            charged = price
        except IntegrityError:
            # 통화 행을 잠갔으니 오지 않는 길이다. 왔다면 다른 요청이 이 분을 먼저 샀다 —
            # 다시 받지 않고 산 것으로 본다.
            logger.warning("call minute already charged call=%s minute=%s", call.id, n)
    call.billed_minutes = n
    call.billed_until = moment + MINUTE
    await db.flush()
    return result(call.billed_until, charged=charged)


async def guard_call_turn(
    db: AsyncSession, *, member_id: int, character_id: int
) -> None:
    """턴 접수 직전의 이용권 확인. 걸려 있는 통화가 없으면 아무것도 하지 않는다.

    통화 판정은 입장(원장)이 다시 한다. 여기서는 통화가 그 사이에 끝났으면 조용히 넘긴다.
    모자라면 `InsufficientCredit` 이 그대로 올라간다. 커밋은 부른 쪽이 한다.
    """
    call_id = await db.scalar(
        select(VideoChatting.id)
        .where(
            VideoChatting.member_id == member_id,
            VideoChatting.character_id == character_id,
            VideoChatting.status == VideoChattingStatus.ACTIVE,
        )
        .limit(1)
    )
    if call_id is None:
        return
    try:
        await ensure_minute_paid(db, call_id=call_id, member_id=member_id)
    except CallBillingError:
        return
