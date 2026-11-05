"""휴대폰 본인인증(KCP) 결과 확인과 저장.

## 클라이언트가 "인증됐다"고 말하는 것은 근거가 아니다

인증창은 앱에서 뜨고, 끝나면 클라이언트가 `identityVerificationId` 를 들고 우리에게
온다. 그 id 말고는 아무것도 받지 않는다 — 이름·생년월일·성인 여부를 클라이언트가
같이 보내오게 하면, 그 값을 고쳐 보내는 것만으로 미성년자가 성인이 된다.

서버는 그 id 로 `GET /identity-verifications/{id}` 를 불러 포트원에 직접 묻고,
`status` 가 `VERIFIED` 인 것과 `verifiedCustomer` 를 거기서 읽는다.

## PG 는 채널 키가 정한다

처음 설계는 다날이었으나 KCP 로 확정했다(ADR-0021). 포트원 V2 가 PG 를 추상화하므로
이 코드는 어느 PG 든 동일하다 — `PORTONE_IDENTITY_CHANNEL_KEY` 가 가리키는 채널이
전부이고, 비어 있으면 라우트는 503 이다.

## 성인 판정 기준

청소년보호법의 "청소년"은 만 19세 미만이되, **만 19세가 되는 해의 1월 1일을 맞이한
사람은 제외**한다. 즉 실무 기준은 만 나이가 아니라 연 나이다.

    올해 - 태어난 해 >= 19   →  성인

생일을 따지는 만 나이로 계산하면 같은 해에 태어난 사람이 생일 전후로 갈려, 국내
연령 등급 기준과 어긋난다. 그래서 판정 결과를 저장하지 않고 `birth_date` 만 남긴다
— 기준이 바뀌면 다시 계산하면 된다.
"""

from __future__ import annotations

import logging
from datetime import date, datetime, timezone

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.member.member_identity import MemberIdentity
from app.services.member.age import ADULT_YEAR_AGE
from app.services.identity.errors import (
    IdentityAlreadyClaimed,
    IdentityLookupFailed,
    IdentityProviderUnreachable,
    IdentityVerificationFailed,
)
from app.services.payment.portone.client import PortOneClient
from app.services.payment.portone.errors import PortOneApiError, PortOneTransportError
from app.services.preregistration_bonus import grant_for_verified_phone

logger = logging.getLogger(__name__)

IDENTITY_VERIFIED = "VERIFIED"
IDENTITY_FAILED = "FAILED"
IDENTITY_READY = "READY"



def _parse_birth_date(raw: object) -> date | None:
    if not raw:
        return None
    try:
        return date.fromisoformat(str(raw)[:10])
    except ValueError:
        logger.warning("본인인증 생년월일을 읽지 못했다: %r", raw)
        return None


def is_adult(identity: MemberIdentity | None, *, today: date | None = None) -> bool:
    """연 나이 기준 성인 여부. 생년월일을 모르면 성인이 아니다.

    모를 때 False 로 두는 이유는, 성인 여부가 틀렸을 때의 손해가 한쪽으로만 크기
    때문이다 — 성인을 막으면 불편하고, 미성년자를 통과시키면 법을 어긴다.
    """
    if identity is None or identity.birth_date is None:
        return False
    reference = today or datetime.now(timezone.utc).date()
    return reference.year - identity.birth_date.year >= ADULT_YEAR_AGE


async def get_identity(db: AsyncSession, member_id: int) -> MemberIdentity | None:
    return await db.scalar(
        select(MemberIdentity).where(MemberIdentity.member_id == member_id)
    )


async def confirm_verification(
    db: AsyncSession,
    client: PortOneClient,
    *,
    member_id: int,
    identity_verification_id: str,
) -> MemberIdentity:
    """인증 건을 포트원에 확인하고 회원에게 붙인다. 재인증이면 덮어쓴다.

    포트원이 조회를 거절하면 `IdentityLookupFailed`(400), 닿지 않으면
    `IdentityProviderUnreachable`(502)다.
    """
    try:
        payload = await client.get_identity_verification(
            identity_verification_id=identity_verification_id
        )
    except PortOneApiError as exc:
        # 우리 상점의 인증 건이 아니거나 없는 id 다. 자세히 알려 줄 것이 없다.
        raise IdentityLookupFailed(str(exc)) from exc
    except PortOneTransportError as exc:
        raise IdentityProviderUnreachable(str(exc)) from exc

    status = str(payload.get("status") or "")
    if status != IDENTITY_VERIFIED:
        raise IdentityVerificationFailed(f"본인인증이 완료되지 않았다: {status or '(없음)'}")

    customer = payload.get("verifiedCustomer")
    customer = customer if isinstance(customer, dict) else {}

    ci = str(customer.get("ci") or "") or None

    # 같은 인증 건을 다른 회원이 이미 썼는지 본다. 남의 인증 id 를 주워 자기 계정에
    # 붙이는 길을 막는다.
    claimed = await db.scalar(
        select(MemberIdentity).where(
            MemberIdentity.identity_verification_id == identity_verification_id
        )
    )
    if claimed is not None and claimed.member_id != member_id:
        raise IdentityAlreadyClaimed("이미 다른 회원에게 사용된 인증이다")

    row = await get_identity(db, member_id)
    if row is None:
        row = MemberIdentity(member_id=member_id)
        db.add(row)

    row.identity_verification_id = identity_verification_id
    row.operator = str(customer.get("operator") or "")[:20] or None
    row.ci = ci
    row.birth_date = _parse_birth_date(customer.get("birthDate"))
    row.gender = str(customer.get("gender") or "")[:10] or None
    is_foreigner = customer.get("isForeigner")
    row.is_foreigner = bool(is_foreigner) if is_foreigner is not None else None
    row.verified_at = datetime.now(timezone.utc)

    # 사전신청 때 이 번호를 적었으면 보너스를 준다. 번호는 여기서 읽기만 하고 저장하지 않는다.
    # 준 수량은 열로 두지 않고 응답에 싣기 위해 인스턴스에 잠깐 붙인다.
    row.preregister_bonus_granted = await grant_for_verified_phone(  # type: ignore[attr-defined]
        db, member_id=member_id, verified_phone=str(customer.get("phoneNumber") or "")
    )

    await db.commit()
    # 로그에 이름·전화번호·ci 를 남기지 않는다. 남기면 로그가 곧 개인정보가 된다.
    logger.info(
        "identity verified member=%s adult=%s", member_id, is_adult(row)
    )
    return row
