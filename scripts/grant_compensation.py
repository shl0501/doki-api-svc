"""회원 전체에게 보상 크레딧을 한 번 준다 — 2026-10-27 네트워크 오류 보상(무상 100).

    uv run python -m scripts.grant_compensation            # 대상만 센다(기본, 아무것도 쓰지 않는다)
    uv run python -m scripts.grant_compensation --execute  # 실제로 준다

## 대상

게스트(`status = 'guest'`)를 뺀 회원 전체. 탈퇴는 행을 지우므로(`services.member.delete`) 따로
거를 것이 없다. 실행을 시작한 순간까지 가입한 회원만 준다 — 도는 동안 새로 가입한 사람은
가입 보너스를 받으므로 이번 보상 대상이 아니다.

## 두 번 돌려도 한 번만

원장 키 `compensation:network-error-2026-10-27` 로 `grant_credits` 를 부른다. 같은 키의 적립이
이미 있는 회원은 건너뛴다(`grant_credits` 의 키 재확인 + `uq_credit_history_member_idempotency`).
중간에 끊겨도 다시 돌리면 남은 회원만 받는다.

## 유효기간

다른 무상 크레딧(가입 보너스·출석)과 같은 `credit.bonus_expire_days`. 행이 없거나 틀리면 주지
않고 멈춘다 — 기한을 지어내 무기한으로 주지 않는다.

회원마다 따로 커밋한다. 한 사람의 실패가 다른 사람의 적립을 되돌리지 않게.
"""

from __future__ import annotations

import argparse
import asyncio
import logging
from dataclasses import dataclass
from datetime import datetime, timezone

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.models.credit.credit_history import CreditHistory
from app.models.member.member import Member
from app.services import app_settings
from app.services.credit.ledger import grant_credits

logger = logging.getLogger(__name__)

AMOUNT = 100
#: 내역 화면의 제목 칸. iOS·웹은 이 값을 그대로 보여 주므로 사유를 여기에 적는다(Android 는 아직
#: 모르는 값을 "크레딧 충전" 으로 보여 준다). 서버는 이 칸으로 아무것도 판정하지 않는다.
TX_TYPE = "네트워크 오류 보상"
REASON = "네트워크 오류 보상"
REFERENCE_TYPE = "compensation"
IDEMPOTENCY_KEY = "compensation:network-error-2026-10-27"


@dataclass
class Report:
    targets: int = 0
    already: int = 0
    granted: int = 0
    failed: int = 0

    @property
    def credits(self) -> int:
        return self.granted * AMOUNT


async def target_ids(db: AsyncSession, *, cutoff: datetime) -> list[int]:
    return list(
        await db.scalars(
            select(Member.id)
            .where(
                or_(Member.status.is_(None), Member.status != "guest"),
                or_(Member.created_at.is_(None), Member.created_at <= cutoff),
            )
            .order_by(Member.id)
        )
    )


async def granted_ids(db: AsyncSession) -> set[int]:
    return set(
        await db.scalars(
            select(CreditHistory.member_id).where(
                CreditHistory.idempotency_key == IDEMPOTENCY_KEY
            )
        )
    )


async def run(
    factory: async_sessionmaker[AsyncSession],
    *,
    execute: bool,
    cutoff: datetime | None = None,
) -> Report:
    cutoff = cutoff or datetime.now(timezone.utc)
    async with factory() as db:
        expire_days = await app_settings.read_in_transaction(
            db, app_settings.CREDIT_BONUS_EXPIRE_DAYS
        )
        ids = await target_ids(db, cutoff=cutoff)
        done = await granted_ids(db)

    report = Report(targets=len(ids), already=len(done.intersection(ids)))
    logger.info(
        "targets=%d already=%d expire_days=%d cutoff=%s execute=%s",
        report.targets, report.already, expire_days, cutoff.isoformat(), execute,
    )
    if not execute:
        return report

    for member_id in ids:
        if member_id in done:
            continue
        async with factory() as db:
            try:
                await grant_credits(
                    db,
                    member_id=member_id,
                    paid=0,
                    bonus=AMOUNT,
                    transaction_type=TX_TYPE,
                    bonus_expire_days=expire_days,
                    reason=REASON,
                    reference_type=REFERENCE_TYPE,
                    idempotency_key=IDEMPOTENCY_KEY,
                )
                await db.commit()
                report.granted += 1
            except Exception:
                await db.rollback()
                report.failed += 1
                logger.exception("compensation failed member=%s", member_id)
    return report


async def _main(execute: bool) -> None:
    from app.db.session import AsyncSessionLocal

    report = await run(AsyncSessionLocal, execute=execute)
    print(
        f"대상 {report.targets}명 · 이미 받음 {report.already}명 · "
        f"이번에 줌 {report.granted}명({report.credits} 크레딧) · 실패 {report.failed}명"
        + ("" if execute else "  [dry-run: 아무것도 쓰지 않음]")
    )


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--execute", action="store_true", help="실제로 적립한다(없으면 세기만)")
    asyncio.run(_main(parser.parse_args().execute))
