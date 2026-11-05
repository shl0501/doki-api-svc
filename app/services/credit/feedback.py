"""앱 안 피드백 보상(2026-10-23, 마이그레이션 151).

정산된 통화가 두 번 이상이면 앱이 별점(1~5)과 한 줄 의견을 묻고, 처음 낸 회원에게 한 번
`promo.feedback.reward` 만큼 무상 크레딧을 준다. 게스트는 받지 않는다. 스위치는
`promo.feedback.enabled`.

**스토어 리뷰와 엮지 않는다.** 스토어 별점·리뷰에 보상을 거는 것은 Google Play·App Store 정책
위반이다. 앱은 피드백을 받은 뒤 높은 별점에게 스토어 공식 리뷰 창을 띄울 수 있지만, 보상은 그 창과
무관하게 이 피드백에 대해 이미 준 것이다.

출석처럼 **만료가 없다**(`bonus_expire_days=0`). 두 번은 `member_feedback.member_id` 유일 제약과
원장 키 `feedback:reward` 가 막는다. 지갑 행을 먼저 잠가 같은 회원의 제출을 줄 세운다.

**묻는 횟수(2026-10-24, 마이그레이션 152).** 창을 닫으면 앱이 `dismiss` 를 부른다. 닫은 뒤
`promo.feedback.retry_days` 일이 지나야 다시 묻고, `promo.feedback.max_asks` 번 닫았으면 더 묻지
않는다. 냈으면 끝이다. 묻을지는 서버가 `ask` 로 정한다 — 앱은 그 값만 따른다.

**자격은 묻기와 지급이 같은 판정(`_eligible`)을 쓴다.** 앱이 창을 띄우지 않았는데 API 를 바로
불러도 정산된 통화가 두 번 미만이면 `submit` 이 `FeedbackNotEligible` 로 거절한다.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.errors import Forbidden
from app.models.member.member_feedback import MemberFeedback, MemberFeedbackPrompt
from app.models.member.member_stage_settlement import MemberStageSettlement
from app.services import app_settings
from app.services.credit.ledger import _locked_user_credit, grant_credits

TX_BONUS = "보너스"
REFERENCE_TYPE = "member_feedback"
COMMENT_MAX = 1000


class FeedbackDisabled(Forbidden):
    """스위치가 꺼졌거나 설정을 못 읽는다. 403 `{code}`."""

    code = "FEEDBACK_DISABLED"
    detail_form = "object"


class FeedbackNotEligible(Forbidden):
    """정산된 통화가 아직 두 번이 안 된다. 403 `{code}`."""

    code = "FEEDBACK_NOT_ELIGIBLE"
    detail_form = "object"


@dataclass(frozen=True)
class FeedbackStatus:
    enabled: bool
    reward: int
    submitted: bool
    #: 지금 물어도 되는가. 정산된 통화 2회 이상이고, 켜져 있고, 안 냈고, 닫기 제한도 통과했을 때.
    ask: bool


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


async def _asking(db: AsyncSession) -> tuple[int, int] | None:
    """(다시 묻기까지 날 수, 최대 횟수). 못 읽으면 None — 묻지 않는다."""
    try:
        days = await app_settings.read_in_transaction(db, app_settings.FEEDBACK_RETRY_DAYS)
        most = await app_settings.read_in_transaction(db, app_settings.FEEDBACK_MAX_ASKS)
    except app_settings.AppSettingError:
        return None
    return days, most


async def _eligible(db: AsyncSession, member_id: int) -> bool:
    """보상 자격 — 정산된 통화 2회 이상. 묻기(`read_status`)와 지급(`submit`)이 함께 쓴다."""
    settled_ids = (await db.scalars(
        select(MemberStageSettlement.id)
        .where(MemberStageSettlement.member_id == member_id)
        .limit(2)
    )).all()
    return len(settled_ids) >= 2


def _aware(at: datetime) -> datetime:
    # sqlite 는 시간대를 떼고 돌려준다. 저장은 늘 UTC 다.
    return at if at.tzinfo else at.replace(tzinfo=timezone.utc)


async def read_status(
    db: AsyncSession, *, member_id: int, now: datetime | None = None
) -> FeedbackStatus:
    enabled, reward = await _settings(db)
    submitted = await _row(db, member_id) is not None
    ask = False
    asking = await _asking(db) if enabled and not submitted else None
    if asking is not None:
        if not await _eligible(db, member_id):
            return FeedbackStatus(enabled, reward, submitted, False)
        days, most = asking
        prompt = await db.get(MemberFeedbackPrompt, member_id)
        if prompt is None or prompt.last_dismissed_at is None:
            ask = True
        elif prompt.dismissed < most:
            now = now or datetime.now(timezone.utc)
            ask = now >= _aware(prompt.last_dismissed_at) + timedelta(days=days)
    return FeedbackStatus(enabled, reward, submitted, ask)


async def dismiss(db: AsyncSession, *, member_id: int, now: datetime | None = None) -> None:
    """창을 닫았다. 닫은 횟수를 하나 올리고 시각을 남긴다. 커밋은 부른 쪽이 한다."""
    now = now or datetime.now(timezone.utc)
    # 같은 회원의 닫기·제출을 줄 세운다(제출과 같은 잠금).
    await _locked_user_credit(db, member_id)
    prompt = await db.get(MemberFeedbackPrompt, member_id)
    if prompt is None:
        db.add(MemberFeedbackPrompt(member_id=member_id, dismissed=1, last_dismissed_at=now))
    else:
        prompt.dismissed += 1
        prompt.last_dismissed_at = now
    await db.flush()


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
    자격이 없으면 `FeedbackNotEligible`. 커밋은 부른 쪽이 한다."""
    enabled, reward = await _settings(db)
    if not enabled:
        raise FeedbackDisabled()
    await _locked_user_credit(db, member_id)
    if await _row(db, member_id) is not None:
        return FeedbackResult(0, True)
    if not await _eligible(db, member_id):
        raise FeedbackNotEligible()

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
