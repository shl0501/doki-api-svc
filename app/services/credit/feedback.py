"""앱 안 피드백 보상(2026-10-23, 마이그레이션 151).

스테이지를 클리어하면 앱이 별점(1~5)과 한 줄 의견을 묻고, 처음 낸 회원에게 한 번
`promo.feedback.reward` 만큼 무상 크레딧을 준다. 게스트는 받지 않는다. 스위치는
`promo.feedback.enabled`.

**스토어 리뷰와 엮지 않는다.** 스토어 별점·리뷰에 보상을 거는 것은 Google Play·App Store 정책
위반이다. 앱은 피드백을 받은 뒤 높은 별점에게 스토어 공식 리뷰 창을 띄울 수 있지만, 보상은 그 창과
무관하게 이 피드백에 대해 이미 준 것이다.

출석처럼 **만료가 없다**(`bonus_expire_days=0`). 두 번은 `member_feedback.member_id` 유일 제약과
원장 키 `feedback:reward` 가 막는다. 지갑 행을 먼저 잠가 같은 회원의 제출을 줄 세운다.
"""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.member.member_feedback import MemberFeedback
from app.services import app_settings
from app.services.credit.ledger import _locked_user_credit, grant_credits

TX_BONUS = "보너스"
REFERENCE_TYPE = "member_feedback"
COMMENT_MAX = 1000


class FeedbackDisabled(Exception):
    """스위치가 꺼졌거나 설정을 못 읽는다."""


@dataclass(frozen=True)
class FeedbackStatus:
    enabled: bool
    reward: int
    submitted: bool


@dataclass(frozen=True)
class FeedbackResult:
    granted: int
    already: bool


async def _settings(db: AsyncSession) -> tuple[bool, int]:
    """(켜짐, 보상). 행이 없거나 틀리면 꺼짐 — 코드가 보상을 지어내지 않는다."""
    try:
        enabled = await app_settings.read_in_transaction(db, app_settings.FEEDBACK_ENABLED)
        reward = await app_settings.read_in_transaction(db, app_settings.FEEDBACK_REWARD)
    except app_settings.AppSettingError:
        return False, 0
    return enabled, reward


async def _row(db: AsyncSession, member_id: int) -> MemberFeedback | None:
    return await db.scalar(select(MemberFeedback).where(MemberFeedback.member_id == member_id))


async def read_status(db: AsyncSession, *, member_id: int) -> FeedbackStatus:
    enabled, reward = await _settings(db)
    return FeedbackStatus(enabled, reward, await _row(db, member_id) is not None)


async def submit(
    db: AsyncSession,
    *,
    member_id: int,
    rating: int,
    comment: str | None,
    platform: str | None,
    locale: str | None,
) -> FeedbackResult:
    """피드백을 남기고 보상한다. 이미 냈으면 `already=True, granted=0`(새 값은 버린다).
    커밋은 부른 쪽이 한다."""
    enabled, reward = await _settings(db)
    if not enabled:
        raise FeedbackDisabled()
    await _locked_user_credit(db, member_id)
    if await _row(db, member_id) is not None:
        return FeedbackResult(0, True)

    text = (comment or "").strip()[:COMMENT_MAX] or None
    try:
        async with db.begin_nested():
            row = MemberFeedback(
                member_id=member_id,
                rating=rating,
                comment=text,
                platform=platform,
                locale=locale,
                granted=reward,
            )
            db.add(row)
            await db.flush()
            if reward > 0:
                await grant_credits(
                    db,
                    member_id=member_id,
                    paid=0,
                    bonus=reward,
                    transaction_type=TX_BONUS,
                    # 만료 없음 — 출석 보상과 같다.
                    bonus_expire_days=0,
                    reason="앱 피드백 보상",
                    reference_type=REFERENCE_TYPE,
                    reference_id=row.id,
                    idempotency_key="feedback:reward",
                )
    except IntegrityError:
        # 잠금을 뚫고 같은 회원의 제출이 먼저 들어왔다.
        if await _row(db, member_id) is None:  # pragma: no cover
            raise
        return FeedbackResult(0, True)
    return FeedbackResult(reward, False)
