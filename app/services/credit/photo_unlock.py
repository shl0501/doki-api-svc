"""유료 채팅 사진의 크레딧 해금.

특별행동 구매(`special_clip`)와 같은 얼개다. 한 transaction 에서 크레딧을 빼고 해금을
기록한다. 가격은 사진마다 다르고 `character_photo.unlock_cost` 가 갖는다.

웹(`services.web_free`)은 사진을 크레딧 없이 푼다. 그래도 해금 행은 남긴다(`spent_credit` 0,
원장 없음) — 다음 접속에도 열려 있어야 하고, 하루 무료 상한이 그 행을 센다.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.errors import DomainError
from app.models.character.character_photo import CharacterPhoto, PhotoAccessTier
from app.models.credit.credit_history import CreditHistory
from app.models.credit.user_credit import UserCredit
from app.models.member.member_photo_unlock import MemberPhotoUnlock
from app.services.pricing import viewer_pays_nothing
from app.services.credit.ledger import _locked_user_credit, spend_credits
from app.services.web_free import KIND_PHOTO, ensure_free_unlock_left, photo_unlock_is_free


class PhotoUnlockError(DomainError, ValueError):
    """`PHOTO_NOT_FOUND` 은 404, 나머지 코드는 409. 본문은 `{code, message, **context}`."""

    def __init__(self, code: str, message: str, **context: object) -> None:
        self.code = code
        self.status_code = 404 if code == "PHOTO_NOT_FOUND" else 409
        self.context = context
        super().__init__(message, extra=context)


@dataclass(frozen=True)
class PhotoUnlockResult:
    wallet: UserCredit
    #: 무료 사진이면 None 이다 — 풀 것이 없어 기록을 남기지 않는다.
    unlock: MemberPhotoUnlock | None
    already_unlocked: bool
    #: 이번 요청이 실제로 뺀 크레딧. 이미 풀었거나 무료면 0 이다.
    spent_credit: int
    spent_paid_credit: int = 0
    spent_free_credit: int = 0


def _ledger_key(idempotency_key: str) -> str:
    return f"photo-unlock:{idempotency_key}"


async def unlock_photo(
    db: AsyncSession,
    *,
    member_id: int,
    photo_id: int,
    character_id: int,
    idempotency_key: str,
    expected_credit_price: int,
    now: datetime | None = None,
) -> PhotoUnlockResult:
    """한 transaction 에서 크레딧 차감과 해금 기록을 함께 만든다."""
    moment = now or datetime.now(timezone.utc)
    wallet = await _locked_user_credit(db, member_id)

    photo = await db.scalar(
        select(CharacterPhoto)
        .where(
            CharacterPhoto.id == photo_id,
            CharacterPhoto.character_id == character_id,
        )
        .with_for_update(read=True)
    )
    if photo is None:
        raise PhotoUnlockError("PHOTO_NOT_FOUND", f"사진을 찾을 수 없습니다: {photo_id}")

    existing = await db.scalar(
        select(MemberPhotoUnlock)
        .where(
            MemberPhotoUnlock.party_id == member_id,
            MemberPhotoUnlock.character_photo_id == photo.id,
        )
        .with_for_update()
    )
    if existing is not None:
        return PhotoUnlockResult(wallet, existing, True, 0)
    if photo.access_tier != PhotoAccessTier.PAID:
        return PhotoUnlockResult(wallet, None, False, 0)
    if await viewer_pays_nothing(db):
        # 해외 접속자 무료: 무료 사진처럼 차감도 해금 기록도 없이 URL 만 준다.
        return PhotoUnlockResult(wallet, None, False, 0)
    if photo_unlock_is_free():
        return await _unlock_free(
            db,
            wallet=wallet,
            member_id=member_id,
            photo=photo,
            expected_credit_price=expected_credit_price,
            moment=moment,
        )

    # 같은 키가 다른 사진의 해금에 이미 쓰였다. 이 사진의 해금이었다면 위에서 돌아갔다.
    reused = await db.scalar(
        select(CreditHistory.id).where(
            CreditHistory.party_id == member_id,
            CreditHistory.idempotency_key == _ledger_key(idempotency_key),
        )
    )
    if reused is not None:
        raise PhotoUnlockError(
            "IDEMPOTENCY_KEY_REUSED",
            "같은 Idempotency-Key를 다른 사진에 사용할 수 없습니다.",
        )

    price = photo.unlock_cost
    if price is None or price <= 0:
        # 유료로 표시됐는데 가격이 없다. 공짜로 풀어 주지 않는다.
        raise PhotoUnlockError(
            "PHOTO_PRICE_UNAVAILABLE", "사진 가격 설정을 확인해 주세요."
        )
    if expected_credit_price != price:
        raise PhotoUnlockError(
            "PRICE_CHANGED", "사진 가격이 변경되었습니다.", credit_price=price
        )

    history, spent_paid, spent_free = await spend_credits(
        db,
        member_id=member_id,
        amount=price,
        reason=f"사진 해금: {photo.title or photo.photo_key}",
        reference_type="member_photo_unlock",
        idempotency_key=_ledger_key(idempotency_key),
        now=moment,
    )
    unlock = MemberPhotoUnlock(
        party_id=member_id,
        character_photo_id=photo.id,
        spent_credit=price,
        credit_history_id=history.id,
        unlocked_at=moment,
    )
    db.add(unlock)
    await db.flush()
    history.reference_id = unlock.id
    await db.flush()
    return PhotoUnlockResult(wallet, unlock, False, price, spent_paid, spent_free)


async def _unlock_free(
    db: AsyncSession,
    *,
    wallet: UserCredit,
    member_id: int,
    photo: CharacterPhoto,
    expected_credit_price: int,
    moment: datetime,
) -> PhotoUnlockResult:
    """웹의 무료 해금. 차감·원장 없이 해금 행만 남긴다.

    목록이 0 을 보여 줬으니 요청도 0 이어야 한다. 옛 가격을 들고 온 화면은 유료 경로와 같은
    `PRICE_CHANGED` 로 돌려보낸다 — 화면이 가격을 다시 읽게.
    """
    if expected_credit_price != 0:
        raise PhotoUnlockError(
            "PRICE_CHANGED", "사진 가격이 변경되었습니다.", credit_price=0
        )
    # 지갑 행을 이미 잠갔으므로 같은 회원의 해금은 여기서 줄을 선다 — 상한이 정확하다.
    await ensure_free_unlock_left(db, member_id=member_id, kind=KIND_PHOTO, now=moment)
    unlock = MemberPhotoUnlock(
        party_id=member_id,
        character_photo_id=photo.id,
        spent_credit=0,
        credit_history_id=None,
        unlocked_at=moment,
    )
    db.add(unlock)
    await db.flush()
    return PhotoUnlockResult(wallet, unlock, False, 0)
