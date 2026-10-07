"""심사용 로그인 — 결제대행사(KG이니시스)·스토어 심사 담당자 전용.

심사 담당자는 카카오·구글로 우리 서비스에 가입할 수 없고, 결제 직전의 휴대폰 본인인증도 할 수 없다
(KG 2026-10-02 회신: "심사 계정으로 로그인하면 인증화면이 뜨니 해제해 달라"). 그래서:

- 아이디·비밀번호 하나로 들어오는 계정을 하나 둔다(`REVIEW_LOGIN_ID`, `REVIEW_LOGIN_PASSWORD_SHA256`).
  **둘 중 하나라도 비어 있으면 404** — 설정하지 않은 환경에 문이 열려 있으면 안 된다.
- 그 계정은 처음 들어올 때 **본인인증을 마친 성인**으로 기록한다(운영사 `REVIEW`). 결제 전
  본인인증 화면이 뜨지 않고, 성인 회원이 보는 화면을 그대로 본다.
- 실패하면 1초를 기다려 돌려준다. 공유 계정 하나라 무차별 대입만 늦추면 된다.

- 처음 들어올 때 결제 내역에 충전 1건(무상 · 실제 결제 아님)과 사용 2건을 한 번만 남긴다
  (`services.member.review_account`). KG 심사 담당자가 내역 화면을 확인해야 했다(2026-10-07).

심사가 끝나면 두 값을 지워 닫는다. 계정과 기록은 남는다(결제·환불 이력을 지우지 않는다).
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import logging
from datetime import date, datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.schemas.auth import GoogleAuthResponse, MemberResponse
from app.config import get_settings
from app.db.session import get_db
from app.models.member.member_identity import MemberIdentity
from app.services.auth import create_access_token, issue_session
from app.services.member import get_or_create_social_member
from app.services.member.review_account import ensure_review_credit_history

router = APIRouter(prefix="/api/v1/auth", tags=["auth"])
logger = logging.getLogger("dokilabs.auth")

REVIEW_SOCIAL_TYPE = "review"
#: 심사 계정의 생년월일. 성인으로 보이기만 하면 된다.
REVIEW_BIRTH_DATE = date(1990, 1, 1)


class ReviewLoginRequest(BaseModel):
    login_id: str = Field(min_length=1, max_length=100)
    password: str = Field(min_length=1, max_length=200)


def _matches(login_id: str, password: str) -> bool:
    settings = get_settings()
    expected_id = settings.review_login_id.strip()
    expected_hash = settings.review_login_password_sha256.strip().lower()
    digest = hashlib.sha256(password.encode("utf-8")).hexdigest()
    return hmac.compare_digest(login_id.strip(), expected_id) and hmac.compare_digest(digest, expected_hash)


@router.post("/review", response_model=GoogleAuthResponse)
async def review_login(body: ReviewLoginRequest, db: AsyncSession = Depends(get_db)):
    settings = get_settings()
    if not settings.review_login_id.strip() or not settings.review_login_password_sha256.strip():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND)
    if not _matches(body.login_id, body.password):
        await asyncio.sleep(1)
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="아이디 또는 비밀번호가 올바르지 않습니다.",
        )

    member, is_new = await get_or_create_social_member(
        db,
        social_type=REVIEW_SOCIAL_TYPE,
        social_id=settings.review_login_id.strip(),
        email=None,
        nickname="심사 계정",
    )
    identity = await db.scalar(select(MemberIdentity).where(MemberIdentity.member_id == member.id))
    if identity is None:
        db.add(
            MemberIdentity(
                member_id=member.id,
                identity_verification_id=f"review-account-{member.id}",
                operator="REVIEW",
                birth_date=REVIEW_BIRTH_DATE,
                is_foreigner=False,
                verified_at=datetime.now(timezone.utc),
            )
        )
    if member.birth_date is None:
        member.birth_date = REVIEW_BIRTH_DATE
    # 심사 담당자가 결제 내역 화면(충전·사용·잔액)을 확인할 수 있도록 한 번만 채운다.
    await ensure_review_credit_history(db, member.id)
    access = create_access_token(member.id)
    refresh = await issue_session(db, member_id=member.id)
    await db.commit()
    logger.info("review login | member_id=%s is_new=%s", member.id, is_new)
    return GoogleAuthResponse(
        access_token=access,
        refresh_token=refresh,
        is_new_user=is_new,
        member=MemberResponse(
            id=member.id,
            email=member.email,
            nickname=member.nickname,
            birth_date=member.birth_date.isoformat() if member.birth_date else None,
            gender=member.gender,
        ),
    )
