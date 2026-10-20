"""채팅방 메시지 크레딧(2026-10-21, 마이그레이션 148).

여자친구가 되면 열리는 채팅방(통화 밖 글 채팅)에서 사용자가 보내는 메시지 한 개마다
`price.chat_message_cost` 를 받는다. 통화 안의 턴은 받지 않는다 — 통화는 도전 값·분 과금
(`call_billing`)이 이미 받는다. 오프닝(캐릭터가 먼저 거는 첫 마디)도 사용자가 보낸 것이 아니라
받지 않는다.

채팅방인지는 "걸려 있는 통화가 없는 사용자 메시지" 로 가른다. 통화 밖 글 채팅은 여자친구에게만
열리는 기능이고(ADR-0015), 클라이언트도 여자친구에게만 채팅방을 연다. 단계를 따로 묻지 않는
이유는 API 를 직접 부르면 단계와 무관하게 글 채팅이 되기 때문이다 — 단계로 거르면 그 길이
공짜가 된다.

게스트와 해외 무료(`services.pricing.viewer_pays_nothing`) 접속자는 내지 않는다. 웹은 통화 밖
글 채팅을 받지 않는다(403 `TEXT_CHAT_DISABLED` 가 먼저다). 가격 행이 없거나 값이 틀리면 0(받지
않음)으로 읽는다.

## 언제 받는가

- 스트림(`messages:stream`): 턴을 원장(`chat_stream_turn`)에 새로 넣는 트랜잭션에서 받는다(키
  `chat-message:{turn_id}`). 모자라면 롤백해 턴도 남지 않고 생성도 시작하지 않는다(402). 같은
  `client_message_id` 의 재시도는 같은 턴이라 다시 받지 않는다. 생성에 들어가기 전에 턴을 지우는
  실패(run 확보 실패 등)는 받은 값을 돌려준다(`refund_message`) — 답을 못 받았는데 값만 나가면
  안 된다.
- 옛 `POST /messages`: 위임(생성) 전에 받는다(키 `chat-message:req:{request_id}`). 위임이
  실패하면 돌려준다.

커밋은 부른 쪽이 한다.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.credit.credit_history import CreditHistory
from app.models.credit.credit_lot import CreditLot
from app.models.credit.credit_lot_movement import CreditLotMovement
from app.services import app_settings
from app.services.credit.ledger import (
    LOT_FREE,
    TX_REFUND,
    _locked_user_credit,
    _sync_total,
    spend_credits,
)
from app.services.member import guest_limits
from app.services.pricing import viewer_pays_nothing

logger = logging.getLogger(__name__)

REFERENCE_TYPE = "chat_message"


def stream_key(turn_id: str) -> str:
    """스트림 턴 한 개의 원장 키. 턴 id 는 uuid 라 회원 사이에서도 겹치지 않는다."""
    return f"chat-message:{turn_id}"


def request_key(request_id: str) -> str:
    """옛 `/messages` 요청 한 개의 원장 키. 원장 키 칸(100자)에 맞게 자른다."""
    return f"chat-message:req:{request_id}"[:100]


async def message_price(db: AsyncSession, *, member_id: int) -> int:
    """이 회원이 지금 채팅 메시지 한 개에 내는 값. 0 이면 받지 않는다.

    돈이 움직이는 자리라 캐시를 거치지 않고 읽는다. 행이 없거나 틀리면 0.
    """
    try:
        price = await app_settings.read_in_transaction(db, app_settings.CHAT_MESSAGE_COST)
    except app_settings.AppSettingError:
        logger.warning("price.chat_message_cost is unavailable; not charging chat messages")
        return 0
    if price <= 0:
        return 0
    if await guest_limits.is_guest(db, member_id):
        return 0
    if await viewer_pays_nothing(db):
        return 0
    return price


async def _charged(db: AsyncSession, *, member_id: int, key: str) -> CreditHistory | None:
    return await db.scalar(
        select(CreditHistory).where(
            CreditHistory.member_id == member_id,
            CreditHistory.idempotency_key == key,
        )
    )


async def charge_message(
    db: AsyncSession, *, member_id: int, key: str, reference_id: int | None = None
) -> int:
    """메시지 한 개의 값을 받는다. 받은 크레딧 수(0 이면 받지 않음)를 낸다.

    같은 키로 이미 받았으면 다시 받지 않는다. 모자라면 `InsufficientCredit` 가 올라간다 —
    부른 쪽이 롤백해 메시지를 남기지 않는다.
    """
    price = await message_price(db, member_id=member_id)
    if price <= 0:
        return 0
    if await _charged(db, member_id=member_id, key=key) is not None:
        return 0
    await spend_credits(
        db,
        member_id=member_id,
        amount=price,
        reason="채팅 메시지",
        reference_type=REFERENCE_TYPE,
        reference_id=reference_id,
        idempotency_key=key,
    )
    return price


async def refund_message(
    db: AsyncSession, *, key: str, member_id: int | None = None
) -> int:
    """받은 메시지 값을 원래 lot 으로 돌려준다. 돌려준 크레딧 수를 낸다.

    답을 만들기 전에 메시지가 버려진 경우에만 부른다. 받은 적이 없거나 이미 돌려줬으면
    아무것도 하지 않는다(키 `{key}:refund`). 그 사이 만료된 lot 의 몫은 되살리지 않는다 —
    환불로 만료를 넘기지 않는다(`commerce.refund_product_purchase` 와 같다).
    """
    stmt = select(CreditHistory).where(
        CreditHistory.idempotency_key == key,
        CreditHistory.reference_type == REFERENCE_TYPE,
        CreditHistory.change_amount < 0,
    )
    if member_id is not None:
        stmt = stmt.where(CreditHistory.member_id == member_id)
    charge = await db.scalar(stmt)
    if charge is None:
        return 0
    member_id = charge.member_id
    refund_key = f"{key}:refund"[:100]
    if await _charged(db, member_id=member_id, key=refund_key) is not None:
        return 0

    moment = datetime.now(timezone.utc)
    wallet = await _locked_user_credit(db, member_id)
    rows = (
        await db.execute(
            select(CreditLotMovement, CreditLot)
            .join(CreditLot, CreditLot.id == CreditLotMovement.credit_lot_id)
            .where(
                CreditLotMovement.credit_history_id == charge.id,
                CreditLotMovement.amount_delta < 0,
            )
            .order_by(CreditLotMovement.id)
            .with_for_update()
        )
    ).all()
    restored: list[tuple[CreditLot, int]] = []
    restored_paid = 0
    restored_free = 0
    for movement, lot in rows:
        amount = -int(movement.amount_delta)
        expires_at = lot.expires_at
        if expires_at is not None and expires_at.tzinfo is None:
            expires_at = expires_at.replace(tzinfo=timezone.utc)
        if expires_at is not None and expires_at <= moment:
            continue
        amount = min(amount, int(lot.initial_amount) - int(lot.remaining_amount))
        if amount <= 0:
            continue
        lot.remaining_amount += amount
        restored.append((lot, amount))
        if lot.credit_type == LOT_FREE:
            restored_free += amount
        else:
            restored_paid += amount

    wallet.paid_credit += restored_paid
    wallet.free_credit += restored_free
    _sync_total(wallet)
    history = CreditHistory(
        member_id=member_id,
        user_credit_id=wallet.id,
        transaction_type=TX_REFUND,
        change_amount=restored_paid + restored_free,
        paid_amount=restored_paid,
        free_amount=restored_free,
        paid_balance_after=wallet.paid_credit,
        free_balance_after=wallet.free_credit,
        reason="채팅 메시지 환불(답을 만들지 못함)",
        reference_type=REFERENCE_TYPE,
        reference_id=charge.reference_id,
        idempotency_key=refund_key,
    )
    db.add(history)
    await db.flush()
    for lot, amount in restored:
        db.add(
            CreditLotMovement(
                credit_history_id=history.id,
                credit_lot_id=lot.id,
                amount_delta=amount,
            )
        )
    await db.flush()
    return restored_paid + restored_free
