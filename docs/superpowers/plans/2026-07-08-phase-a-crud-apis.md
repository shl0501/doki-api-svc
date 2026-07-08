# Phase A — 인프라-light CRUD API Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** `api-spec.html`의 인프라-light 엔드포인트 16개(인증·세션, 캐릭터, 갤러리, 쇼츠, 대화 목록·로그, 크레딧 조회)를 구현해 프론트가 화면별로 `SampleData`를 실데이터로 대체할 수 있게 한다. chat 파이프라인(LLM·TTS·영상)과 IAP 결제는 범위 밖(Phase B).

**Architecture:** 기존 FastAPI + SQLAlchemy 2.x async 스택. 라우트는 얇게, 로직은 `app/services/<domain>/`에, 응답 스키마는 `app/api/schemas/`에 둔다. 커서 페이지네이션은 `app/services/common/cursor.py` 재사용. **가장 중요한 선행 과제:** 현재 `/auth/apple`·`/auth/google`는 DB를 쓰지 않는 stateless 방식(member_id를 provider sub 해시로 생성, Member 행 미생성)이라 follow·like·credit·conversation의 FK(member_id → member.id)가 성립하지 않는다. Task 1~3에서 로그인을 **DB 영속화**로 전환해 실제 Member PK를 발급하는 것이 나머지 전부의 전제다.

**Tech Stack:** FastAPI, SQLAlchemy 2.x (async, Mapped), alembic, PyJWT, pytest + aiosqlite 인메모리, uv

**전제 사실 (계획 수립 시 검증됨):**
- 현재 구현된 라우트: `POST /api/v1/auth/apple`·`/auth/google`(stateless), `GET /api/v1/characters/{id}`, `/health`. 나머지 미구현.
- `deps.py`에 `get_optional_member_id`만 있음 (필수 인증 dep 없음 → Task 1에서 추가).
- `services/common/cursor.py`에 `encode_cursor`/`decode_cursor` 존재.
- 캐릭터 프로필은 `character_get.py` + `CharacterProfileResponse`로 구현돼 있고 `gallery_count` 반환.
- 모델은 alembic 009까지 반영됨. auth_session·shorts·shorts_like·gallery(caption/created_at)·character.is_online 존재.
- 테스트: `tests/conftest.py`의 aiosqlite 인메모리 `db`/`client` 픽스처, `Base.metadata.create_all`. DB 없이 실행. 현재 30 passed.
- 전체 테스트 명령: `uv run pytest`.
- **SQLite PK 자동증가 (Task 1에서 해결됨):** `tests/conftest.py`에 `@compiles(BigInteger, "sqlite")` → `"INTEGER"` 규칙이 있어, id 없이 INSERT하는 서비스 코드(upsert·follow·like·통화 마커 등)가 테스트에서 자동증가 PK를 받는다. 서비스 코드에서 `Member(...)`, `CharacterFollow(...)` 등을 **id 없이 생성해도 된다**(운영은 Postgres BIGSERIAL, 테스트는 이 규칙으로 처리).
- 응답 필드는 snake_case, 에러는 FastAPI `detail` 규약(클라이언트가 파싱).
- **인증 필요 규칙:** 조회 계열은 `get_optional_member_id`(비로그인 허용, liked=false 등), 쓰기 계열(follow/like/refresh/me)은 `get_required_member_id`(401).

---

### Task 0: 베이스라인 정리 + 작업 브랜치

**Files:** 없음 (git 작업)

- [ ] **Step 1: 미커밋 문서 커밋**

현재 `docs/erd-diagram.html`, `docs/schema.sql`가 untracked다. 먼저 커밋한다.

```bash
git add docs/erd-diagram.html docs/schema.sql docs/superpowers/plans/2026-07-08-phase-a-crud-apis.md
git commit -m "docs: ERD 다이어그램·schema.sql·Phase A 계획 추가

Co-Authored-By: Claude Fable 5 <noreply@anthropic.com>"
```

- [ ] **Step 2: 기준선 테스트 + 브랜치 생성**

```bash
uv run pytest
git checkout -b feature/phase-a-apis
```

Expected: `30 passed`, `Switched to a new branch 'feature/phase-a-apis'`

---

### Task 1: 인증 영속화 스키마 + 리프레시 토큰 서비스

member에 email 컬럼을 추가하고, member_social_auth를 (social_type, social_account) 유니크로 만들어 소셜 로그인 upsert 키를 확보한다. 리프레시 토큰 발급/회전 서비스를 만든다.

**Files:**
- Modify: `app/models/member/member.py`, `app/models/member/member_social_auth.py`
- Create: `alembic/versions/010_auth_persistence.py`, `app/services/auth/refresh_tokens.py`
- Modify: `app/services/auth/__init__.py`
- Test: `tests/models/test_auth_persistence.py`, `tests/services/test_refresh_tokens.py`

- [ ] **Step 1: 실패 테스트 — 모델 컬럼/제약**

`tests/models/test_auth_persistence.py`:

```python
import pytest
from sqlalchemy.exc import IntegrityError

from app.models.member.member import Member
from app.models.member.member_social_auth import MemberSocialAuth


async def test_member_has_email(db):
    m = Member(id=1, status="active", email="user@example.com", nickname="재원")
    db.add(m)
    await db.flush()
    assert m.email == "user@example.com"


async def test_social_auth_unique_per_type_account(db):
    db.add(Member(id=1, status="active"))
    await db.flush()
    db.add(MemberSocialAuth(id=1, member_id=1, social_type="google", social_account="sub-123"))
    await db.flush()
    db.add(MemberSocialAuth(id=2, member_id=1, social_type="google", social_account="sub-123"))
    with pytest.raises(IntegrityError):
        await db.flush()
```

- [ ] **Step 2: 실패 확인**

Run: `uv run pytest tests/models/test_auth_persistence.py -v`
Expected: FAIL — Member에 email 인자 없음 / 중복이 IntegrityError를 안 냄

- [ ] **Step 3: 모델 수정**

`app/models/member/member.py` — `status` 컬럼 아래에 추가 (`Optional` 이미 임포트됨):

```python
    email: Mapped[Optional[str]] = mapped_column(String(255))
```

(파일 상단 import에 `String`이 없으면 `from sqlalchemy import BigInteger, String`으로 보강)

`app/models/member/member_social_auth.py` — 클래스에 `UniqueConstraint` 추가:

```python
from sqlalchemy import BigInteger, ForeignKey, String, UniqueConstraint
# ...
class MemberSocialAuth(Base):
    __tablename__ = "member_social_auth"
    __table_args__ = (
        UniqueConstraint("social_type", "social_account", name="uq_social_auth_type_account"),
    )
```

- [ ] **Step 4: 통과 확인**

Run: `uv run pytest tests/models/test_auth_persistence.py -v`
Expected: PASS

- [ ] **Step 5: 마이그레이션 010**

`alembic/versions/010_auth_persistence.py`:

```python
"""인증 영속화 — member.email, member_social_auth 유니크

Revision ID: 010_auth_persistence
Revises: 009_erd_v2
Create Date: 2026-07-08
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "010_auth_persistence"
down_revision: Union[str, None] = "009_erd_v2"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("member", sa.Column("email", sa.String(255), nullable=True))
    op.create_unique_constraint(
        "uq_social_auth_type_account",
        "member_social_auth",
        ["social_type", "social_account"],
    )


def downgrade() -> None:
    op.drop_constraint("uq_social_auth_type_account", "member_social_auth", type_="unique")
    op.drop_column("member", "email")
```

Run: `uv run alembic upgrade 009_erd_v2:010_auth_persistence --sql`
Expected: `ALTER TABLE member ADD COLUMN email`·`ALTER TABLE member_social_auth ADD CONSTRAINT` 출력, 무오류

- [ ] **Step 6: 실패 테스트 — 리프레시 토큰 서비스**

`tests/services/test_refresh_tokens.py`:

```python
import pytest
from fastapi import HTTPException

from app.models.member.member import Member
from app.services.auth.refresh_tokens import (
    generate_refresh_token,
    hash_refresh_token,
    issue_session,
    rotate_session,
)


def test_hash_is_deterministic_and_hides_raw():
    raw = generate_refresh_token()
    h = hash_refresh_token(raw)
    assert h == hash_refresh_token(raw)
    assert raw not in h
    assert len(h) == 64  # sha256 hex


async def test_issue_and_rotate(db):
    db.add(Member(id=1, status="active"))
    await db.flush()

    raw = await issue_session(db, member_id=1)
    assert isinstance(raw, str) and len(raw) > 20

    member_id, new_raw = await rotate_session(db, raw)
    assert member_id == 1
    assert new_raw != raw

    # 회전 후 옛 토큰은 무효
    with pytest.raises(HTTPException):
        await rotate_session(db, raw)


async def test_rotate_rejects_unknown_token(db):
    with pytest.raises(HTTPException):
        await rotate_session(db, "nonexistent")
```

- [ ] **Step 7: 실패 확인**

Run: `uv run pytest tests/services/test_refresh_tokens.py -v`
Expected: FAIL — `No module named 'app.services.auth.refresh_tokens'`

- [ ] **Step 8: 리프레시 서비스 구현**

`app/services/auth/refresh_tokens.py`:

```python
import hashlib
import secrets
from datetime import datetime, timedelta, timezone

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.member.auth_session import AuthSession

REFRESH_TTL_DAYS = 14


def generate_refresh_token() -> str:
    return secrets.token_urlsafe(48)


def hash_refresh_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


async def issue_session(db: AsyncSession, *, member_id: int) -> str:
    raw = generate_refresh_token()
    db.add(
        AuthSession(
            member_id=member_id,
            refresh_token_hash=hash_refresh_token(raw),
            expires_at=datetime.now(timezone.utc) + timedelta(days=REFRESH_TTL_DAYS),
        )
    )
    await db.flush()
    return raw


async def rotate_session(db: AsyncSession, raw_token: str) -> tuple[int, str]:
    session = await db.scalar(
        select(AuthSession).where(AuthSession.refresh_token_hash == hash_refresh_token(raw_token))
    )
    expires_at = session.expires_at if session else None
    if expires_at is not None and expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=timezone.utc)
    if session is None or expires_at < datetime.now(timezone.utc):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="리프레시 토큰이 유효하지 않습니다.",
            headers={"WWW-Authenticate": "Bearer"},
        )
    member_id = session.member_id
    await db.delete(session)
    await db.flush()
    new_raw = await issue_session(db, member_id=member_id)
    return member_id, new_raw
```

`app/services/auth/__init__.py`에 재수출 추가:

```python
from app.services.auth.refresh_tokens import (
    generate_refresh_token,
    hash_refresh_token,
    issue_session,
    rotate_session,
)
```

그리고 `__all__`에 `"generate_refresh_token", "hash_refresh_token", "issue_session", "rotate_session"` 추가.

- [ ] **Step 9: 통과 + 전체 확인**

Run: `uv run pytest`
Expected: 전체 PASS (30 + 신규 5 = 35)

- [ ] **Step 10: 커밋**

```bash
git add app/models/member alembic/versions/010_auth_persistence.py app/services/auth tests/models/test_auth_persistence.py tests/services/test_refresh_tokens.py
git commit -m "feat: 인증 영속화 스키마(member.email, social_auth 유니크) + 리프레시 토큰 서비스

Co-Authored-By: Claude Fable 5 <noreply@anthropic.com>"
```

---

### Task 2: DB 기반 소셜 로그인 + 필수 인증 dep

로그인을 stateless 해시에서 DB upsert로 전환한다. Member/MemberSocialAuth를 upsert하고 실제 PK를 member_id로 발급하며, 액세스+리프레시 토큰을 함께 반환하고 auth_session을 생성한다.

**Files:**
- Create: `app/services/member/__init__.py`, `app/services/member/upsert.py`
- Modify: `app/api/deps.py`, `app/api/routes/auth.py`, `app/api/schemas/auth.py`
- Test: `tests/services/test_member_upsert.py`, `tests/routes/test_auth_persistence.py`

- [ ] **Step 1: 실패 테스트 — upsert 서비스**

`tests/services/test_member_upsert.py`:

```python
from app.models.member.member import Member
from app.models.member.member_social_auth import MemberSocialAuth
from app.services.member.upsert import get_or_create_social_member


async def test_creates_member_and_link_on_first_login(db):
    member, is_new = await get_or_create_social_member(
        db, social_type="google", social_id="sub-1", email="a@b.com", nickname="Amy"
    )
    assert is_new is True
    assert member.id is not None
    assert member.email == "a@b.com"
    assert member.status == "active"

    link = await db.scalar(
        MemberSocialAuth.__table__.select().where(MemberSocialAuth.social_account == "sub-1")
    )
    assert link is not None


async def test_returns_existing_member_on_repeat_login(db):
    first, _ = await get_or_create_social_member(
        db, social_type="google", social_id="sub-1", email="a@b.com", nickname="Amy"
    )
    second, is_new = await get_or_create_social_member(
        db, social_type="google", social_id="sub-1", email=None, nickname=None
    )
    assert is_new is False
    assert second.id == first.id


async def test_same_sub_different_provider_is_distinct(db):
    g, _ = await get_or_create_social_member(db, social_type="google", social_id="x", email=None, nickname=None)
    a, is_new = await get_or_create_social_member(db, social_type="apple", social_id="x", email=None, nickname=None)
    assert is_new is True
    assert a.id != g.id
```

- [ ] **Step 2: 실패 확인**

Run: `uv run pytest tests/services/test_member_upsert.py -v`
Expected: FAIL — `No module named 'app.services.member'`

- [ ] **Step 3: upsert 서비스 구현**

`app/services/member/__init__.py`:

```python
from app.services.member.upsert import get_or_create_social_member

__all__ = ["get_or_create_social_member"]
```

`app/services/member/upsert.py`:

```python
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.member.member import Member
from app.models.member.member_social_auth import MemberSocialAuth


async def get_or_create_social_member(
    db: AsyncSession,
    *,
    social_type: str,
    social_id: str,
    email: str | None,
    nickname: str | None,
) -> tuple[Member, bool]:
    """소셜 로그인 identity로 Member를 조회하거나 생성한다. (member, is_new_user) 반환."""
    link = await db.scalar(
        select(MemberSocialAuth).where(
            MemberSocialAuth.social_type == social_type,
            MemberSocialAuth.social_account == social_id,
        )
    )
    if link is not None:
        member = await db.get(Member, link.member_id)
        if email and not member.email:
            member.email = email
        if nickname and not member.nickname:
            member.nickname = nickname
        await db.flush()
        return member, False

    member = Member(status="active", email=email, nickname=nickname)
    db.add(member)
    await db.flush()
    db.add(
        MemberSocialAuth(member_id=member.id, social_type=social_type, social_account=social_id)
    )
    await db.flush()
    return member, True
```

- [ ] **Step 4: 통과 확인**

Run: `uv run pytest tests/services/test_member_upsert.py -v`
Expected: PASS

- [ ] **Step 5: 필수 인증 dep + 응답 스키마 확장**

`app/api/deps.py`에 추가:

```python
from fastapi import Depends, HTTPException, status
# ...
def get_required_member_id(
    credentials: HTTPAuthorizationCredentials | None = Depends(security),
) -> int:
    if credentials is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="로그인이 필요합니다.",
            headers={"WWW-Authenticate": "Bearer"},
        )
    payload = decode_access_token(credentials.credentials)
    return int(payload["sub"])
```

`app/api/schemas/auth.py`의 `GoogleAuthResponse`에 `refresh_token` 추가 (프론트는 미지의 필드를 무시하므로 하위호환):

```python
class GoogleAuthResponse(BaseModel):
    access_token: str
    refresh_token: str
    is_new_user: bool
    member: MemberResponse
```

- [ ] **Step 6: 실패 테스트 — 로그인 영속화 (라우트)**

`tests/routes/test_auth_persistence.py`: verify 함수를 monkeypatch로 대체해 실제 OIDC 없이 테스트한다.

```python
import pytest

from app.models.member.member import Member
from app.services import auth as auth_service


@pytest.fixture
def fake_google(monkeypatch):
    async def _verify(_token):
        return {"sub": "google-sub-1", "email": "u@ex.com", "name": "유저"}
    monkeypatch.setattr("app.api.routes.auth.verify_google_id_token", _verify)


async def test_google_login_persists_member(client, db, fake_google):
    r = await client.post("/api/v1/auth/google", json={"id_token": "x" * 20})
    assert r.status_code == 200
    body = r.json()
    assert body["is_new_user"] is True
    assert body["access_token"] and body["refresh_token"]
    assert body["member"]["email"] == "u@ex.com"

    mid = body["member"]["id"]
    member = await db.get(Member, mid)
    assert member is not None and member.status == "active"


async def test_second_login_same_sub_not_new(client, db, fake_google):
    r1 = await client.post("/api/v1/auth/google", json={"id_token": "x" * 20})
    r2 = await client.post("/api/v1/auth/google", json={"id_token": "x" * 20})
    assert r2.json()["is_new_user"] is False
    assert r2.json()["member"]["id"] == r1.json()["member"]["id"]
```

- [ ] **Step 7: 실패 확인**

Run: `uv run pytest tests/routes/test_auth_persistence.py -v`
Expected: FAIL — 응답에 refresh_token 없음 / member가 DB에 없음

- [ ] **Step 8: 로그인 라우트를 DB 기반으로 재작성**

`app/api/routes/auth.py` 전체 교체:

```python
import logging

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.schemas.auth import (
    AppleAuthRequest,
    GoogleAuthRequest,
    GoogleAuthResponse,
    MemberResponse,
)
from app.db.session import get_db
from app.services.auth import (
    AUTH_FAILED_MESSAGE,
    create_access_token,
    issue_session,
    verify_apple_id_token,
    verify_google_id_token,
)
from app.services.member import get_or_create_social_member

router = APIRouter(prefix="/api/v1/auth", tags=["auth"])
logger = logging.getLogger("dokilabs.auth")


async def _login(db, *, social_type, claims) -> GoogleAuthResponse:
    sub = claims.get("sub")
    if not sub:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=AUTH_FAILED_MESSAGE,
            headers={"WWW-Authenticate": "Bearer"},
        )
    member, is_new = await get_or_create_social_member(
        db,
        social_type=social_type,
        social_id=sub,
        email=claims.get("email"),
        nickname=claims.get("name"),
    )
    access = create_access_token(member.id)
    refresh = await issue_session(db, member_id=member.id)
    await db.commit()
    logger.info("login success | provider=%s member_id=%s is_new=%s", social_type, member.id, is_new)
    return GoogleAuthResponse(
        access_token=access,
        refresh_token=refresh,
        is_new_user=is_new,
        member=MemberResponse(id=member.id, email=member.email, nickname=member.nickname),
    )


@router.post("/apple", response_model=GoogleAuthResponse)
async def apple_auth(body: AppleAuthRequest, db: AsyncSession = Depends(get_db)):
    claims = await verify_apple_id_token(body.id_token)
    return await _login(db, social_type="apple", claims=claims)


@router.post("/google", response_model=GoogleAuthResponse)
async def google_auth(body: GoogleAuthRequest, db: AsyncSession = Depends(get_db)):
    claims = await verify_google_id_token(body.id_token)
    return await _login(db, social_type="google", claims=claims)
```

- [ ] **Step 9: 통과 + 전체 확인**

Run: `uv run pytest`
Expected: 전체 PASS (35 + 신규 5 = 40)

- [ ] **Step 10: 커밋**

```bash
git add app/services/member app/api/deps.py app/api/routes/auth.py app/api/schemas/auth.py tests/services/test_member_upsert.py tests/routes/test_auth_persistence.py
git commit -m "feat: DB 기반 소셜 로그인(Member upsert + auth_session) + 필수 인증 dep

Co-Authored-By: Claude Fable 5 <noreply@anthropic.com>"
```

---

### Task 3: 세션 엔드포인트 — refresh, guest, members/me

**Files:**
- Create: `app/api/routes/members.py`, `app/api/schemas/member.py`, `app/services/member/profile.py`
- Modify: `app/api/routes/auth.py`, `app/api/schemas/auth.py`, `app/api/router.py`, `app/services/member/__init__.py`
- Test: `tests/routes/test_session.py`, `tests/routes/test_members_me.py`

- [ ] **Step 1: 실패 테스트 — refresh / guest / me**

`tests/routes/test_session.py`:

```python
import pytest

from app.services import auth as auth_service


@pytest.fixture
def fake_google(monkeypatch):
    async def _verify(_token):
        return {"sub": "g-1", "email": "u@ex.com", "name": "U"}
    monkeypatch.setattr("app.api.routes.auth.verify_google_id_token", _verify)


async def test_refresh_rotates_token(client, db, fake_google):
    login = (await client.post("/api/v1/auth/google", json={"id_token": "x" * 20})).json()
    r = await client.post("/api/v1/auth/refresh", json={"refresh_token": login["refresh_token"]})
    assert r.status_code == 200
    body = r.json()
    assert body["access_token"] and body["refresh_token"]
    assert body["refresh_token"] != login["refresh_token"]


async def test_refresh_rejects_bad_token(client, db):
    r = await client.post("/api/v1/auth/refresh", json={"refresh_token": "nope"})
    assert r.status_code == 401


async def test_guest_creates_member(client, db):
    r = await client.post("/api/v1/auth/guest", json={})
    assert r.status_code == 200
    body = r.json()
    assert body["access_token"] and body["refresh_token"]
    assert body["member"]["nickname"] is None
    assert body["is_new_user"] is True
```

`tests/routes/test_members_me.py`:

```python
import pytest

from app.models.character.character import Character
from app.models.character.character_follow import CharacterFollow
from app.models.credit.user_credit import UserCredit
from app.services.auth import create_access_token


def _auth(member_id):
    return {"Authorization": f"Bearer {create_access_token(member_id)}"}


async def _make_member(db, mid, **kw):
    from app.models.member.member import Member
    m = Member(id=mid, status="active", **kw)
    db.add(m)
    await db.flush()
    return m


async def test_me_returns_profile(client, db):
    await _make_member(db, 1, email="u@ex.com", nickname="유저")
    db.add(UserCredit(id=1, user_id=1, total_credit=2400))
    db.add(Character(id=1, voice_id=9))
    db.add(CharacterFollow(id=1, member_id=1, character_id=1))
    await db.flush()

    r = await client.get("/api/v1/members/me", headers=_auth(1))
    assert r.status_code == 200
    body = r.json()
    assert body["email"] == "u@ex.com"
    assert body["credit_balance"] == 2400
    assert body["following_count"] == 1


async def test_me_requires_auth(client, db):
    r = await client.get("/api/v1/members/me")
    assert r.status_code == 401


async def test_me_zero_credit_when_no_row(client, db):
    await _make_member(db, 1)
    r = await client.get("/api/v1/members/me", headers=_auth(1))
    assert r.json()["credit_balance"] == 0
```

- [ ] **Step 2: 실패 확인**

Run: `uv run pytest tests/routes/test_session.py tests/routes/test_members_me.py -v`
Expected: FAIL — 엔드포인트 없음(404/405)

- [ ] **Step 3: 스키마**

`app/api/schemas/auth.py`에 추가:

```python
class RefreshRequest(BaseModel):
    refresh_token: str = Field(min_length=10, max_length=512)


class GuestRequest(BaseModel):
    device_id: Optional[str] = Field(default=None, max_length=255)
```

`app/api/schemas/member.py` (신규):

```python
from typing import Optional

from pydantic import BaseModel


class MeResponse(BaseModel):
    id: int
    email: Optional[str]
    nickname: Optional[str]
    credit_balance: int
    following_count: int
```

- [ ] **Step 4: me 서비스**

`app/services/member/profile.py`:

```python
from dataclasses import dataclass

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.character.character_follow import CharacterFollow
from app.models.credit.user_credit import UserCredit
from app.models.member.member import Member


@dataclass
class MeResult:
    member: Member
    credit_balance: int
    following_count: int


async def get_me(db: AsyncSession, member_id: int) -> MeResult | None:
    member = await db.get(Member, member_id)
    if member is None:
        return None
    balance = await db.scalar(
        select(func.coalesce(func.sum(UserCredit.total_credit), 0)).where(
            UserCredit.user_id == member_id
        )
    )
    following = await db.scalar(
        select(func.count(CharacterFollow.id)).where(CharacterFollow.member_id == member_id)
    )
    return MeResult(member=member, credit_balance=int(balance or 0), following_count=int(following or 0))
```

`app/services/member/__init__.py`에 `get_me` 재수출 추가:

```python
from app.services.member.profile import get_me
```
그리고 `__all__`에 `"get_me"` 추가.

- [ ] **Step 5: refresh / guest 라우트 (auth.py에 추가)**

`app/api/routes/auth.py` 상단 import에 추가:

```python
from app.api.schemas.auth import GuestRequest, RefreshRequest
from app.services.auth import create_access_token, issue_session, rotate_session
from app.models.member.member import Member
```

그리고 라우트 2개 추가:

```python
@router.post("/refresh", response_model=GoogleAuthResponse)
async def refresh(body: RefreshRequest, db: AsyncSession = Depends(get_db)):
    member_id, new_refresh = await rotate_session(db, body.refresh_token)
    member = await db.get(Member, member_id)
    access = create_access_token(member_id)
    await db.commit()
    return GoogleAuthResponse(
        access_token=access,
        refresh_token=new_refresh,
        is_new_user=False,
        member=MemberResponse(
            id=member.id,
            email=member.email if member else None,
            nickname=member.nickname if member else None,
        ),
    )


@router.post("/guest", response_model=GoogleAuthResponse)
async def guest(body: GuestRequest, db: AsyncSession = Depends(get_db)):
    member = Member(status="guest")
    db.add(member)
    await db.flush()
    access = create_access_token(member.id)
    refresh = await issue_session(db, member_id=member.id)
    await db.commit()
    return GoogleAuthResponse(
        access_token=access,
        refresh_token=refresh,
        is_new_user=True,
        member=MemberResponse(id=member.id, email=None, nickname=None),
    )
```

(참고: device_id 기반 게스트 dedup은 2차. 현재는 매 호출 새 게스트 member 생성 — 프론트가 토큰을 Keychain에 보관해 설치당 1회만 호출하므로 허용.)

- [ ] **Step 6: members 라우트 + 등록**

`app/api/routes/members.py` (신규):

```python
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_required_member_id
from app.api.schemas.member import MeResponse
from app.db.session import get_db
from app.services.member import get_me

router = APIRouter(prefix="/api/v1", tags=["members"])


@router.get("/members/me", response_model=MeResponse)
async def read_me(
    db: AsyncSession = Depends(get_db),
    member_id: int = Depends(get_required_member_id),
):
    result = await get_me(db, member_id)
    if result is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="회원을 찾을 수 없습니다.")
    return MeResponse(
        id=result.member.id,
        email=result.member.email,
        nickname=result.member.nickname,
        credit_balance=result.credit_balance,
        following_count=result.following_count,
    )
```

`app/api/router.py`에 members 라우터 추가:

```python
from app.api.routes import auth, health, members
# ...
api_router.include_router(members.router)
```

- [ ] **Step 7: 통과 + 전체 확인**

Run: `uv run pytest`
Expected: 전체 PASS (40 + 신규 6 = 46)

- [ ] **Step 8: 커밋**

```bash
git add app/api/routes/auth.py app/api/routes/members.py app/api/schemas/auth.py app/api/schemas/member.py app/api/router.py app/services/member tests/routes/test_session.py tests/routes/test_members_me.py
git commit -m "feat: 세션 엔드포인트 refresh·guest·members/me

Co-Authored-By: Claude Fable 5 <noreply@anthropic.com>"
```

---

### Task 4: 캐릭터 목록·검색

`GET /characters`(커서 목록), `GET /characters/search?q=`(이름·핸들·소개 검색). 기존 `GET /characters/{id}`는 유지.

**Files:**
- Create: `app/api/schemas/character_list.py`, `app/services/character/character_list.py`
- Modify: `app/api/routes/characters.py`, `app/services/character/__init__.py`
- Test: `tests/routes/test_characters_list.py`

- [ ] **Step 1: 실패 테스트**

`tests/routes/test_characters_list.py`:

```python
from app.models.character.character import Character


async def _make(db, cid, name, handle=None, follower=0):
    db.add(Character(id=cid, voice_id=9, name=name, handle=handle, total_follower=follower))
    await db.flush()


async def test_list_returns_characters(client, db):
    await _make(db, 1, "Vivian", "vivian_ai", 18000)
    await _make(db, 2, "Iris", "iris_ai", 22000)

    r = await client.get("/api/v1/characters?limit=10")
    assert r.status_code == 200
    body = r.json()
    assert len(body["characters"]) == 2
    assert {c["name"] for c in body["characters"]} == {"Vivian", "Iris"}
    assert body["characters"][0]["id"] is not None


async def test_list_paginates(client, db):
    for i in range(1, 6):
        await _make(db, i, f"C{i}")
    first = (await client.get("/api/v1/characters?limit=2")).json()
    assert len(first["characters"]) == 2
    assert first["next_cursor"]
    second = (await client.get(f"/api/v1/characters?limit=2&cursor={first['next_cursor']}")).json()
    assert len(second["characters"]) == 2
    ids_first = {c["id"] for c in first["characters"]}
    ids_second = {c["id"] for c in second["characters"]}
    assert ids_first.isdisjoint(ids_second)


async def test_search_by_name(client, db):
    await _make(db, 1, "Vivian", "vivian_ai")
    await _make(db, 2, "Iris", "iris_ai")
    r = await client.get("/api/v1/characters/search?q=viv")
    assert r.status_code == 200
    names = [c["name"] for c in r.json()["characters"]]
    assert names == ["Vivian"]


async def test_search_empty_query_rejected(client, db):
    r = await client.get("/api/v1/characters/search?q=")
    assert r.status_code == 422
```

- [ ] **Step 2: 실패 확인**

Run: `uv run pytest tests/routes/test_characters_list.py -v`
Expected: FAIL — 404

- [ ] **Step 3: 스키마**

`app/api/schemas/character_list.py`:

```python
from typing import Optional

from pydantic import BaseModel


class CharacterCard(BaseModel):
    id: int
    name: Optional[str]
    handle: Optional[str]
    description: Optional[str]
    follower_count: Optional[int]
    online: bool


class CharacterListResponse(BaseModel):
    characters: list[CharacterCard]
    next_cursor: Optional[str] = None
```

- [ ] **Step 4: 서비스**

`app/services/character/character_list.py`:

```python
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.character.character import Character
from app.services.common.cursor import encode_cursor


async def list_characters(
    db: AsyncSession,
    *,
    query: str | None = None,
    cursor_id: int | None = None,
    limit: int = 20,
) -> tuple[list[Character], str | None]:
    stmt = select(Character)
    if query:
        like = f"%{query}%"
        stmt = stmt.where(
            Character.name.ilike(like)
            | Character.handle.ilike(like)
            | Character.introduce.ilike(like)
        )
    if cursor_id is not None:
        stmt = stmt.where(Character.id > cursor_id)
    stmt = stmt.order_by(Character.id).limit(limit + 1)

    rows = list(await db.scalars(stmt))
    next_cursor = None
    if len(rows) > limit:
        rows = rows[:limit]
        next_cursor = encode_cursor({"id": rows[-1].id})
    return rows, next_cursor
```

`app/services/character/__init__.py`에 `list_characters` 재수출 추가.

- [ ] **Step 5: 라우트**

`app/api/routes/characters.py`에 추가 (기존 import에 아래 보강):

```python
from typing import Annotated

from fastapi import Query

from app.api.schemas.character_list import CharacterCard, CharacterListResponse
from app.services.character import list_characters
from app.services.common.cursor import decode_cursor
```

라우트 2개 추가 (주의: `/characters/search`를 `/characters/{character_id}`보다 **먼저** 선언해야 라우팅 충돌이 없다):

```python
def _to_cards(rows) -> list[CharacterCard]:
    return [
        CharacterCard(
            id=c.id,
            name=c.name,
            handle=c.handle,
            description=c.introduce,
            follower_count=c.total_follower,
            online=bool(c.is_online),
        )
        for c in rows
    ]


@router.get("/characters/search", response_model=CharacterListResponse)
async def search_characters(
    q: Annotated[str, Query(min_length=1, max_length=100)],
    limit: Annotated[int, Query(ge=1, le=50)] = 20,
    db: AsyncSession = Depends(get_db),
):
    rows, next_cursor = await list_characters(db, query=q, limit=limit)
    return CharacterListResponse(characters=_to_cards(rows), next_cursor=next_cursor)


@router.get("/characters", response_model=CharacterListResponse)
async def list_all_characters(
    cursor: str | None = None,
    limit: Annotated[int, Query(ge=1, le=50)] = 20,
    db: AsyncSession = Depends(get_db),
):
    cursor_id = decode_cursor(cursor)["id"] if cursor else None
    rows, next_cursor = await list_characters(db, cursor_id=cursor_id, limit=limit)
    return CharacterListResponse(characters=_to_cards(rows), next_cursor=next_cursor)
```

주의: 기존 `@router.get("/characters/{character_id}")`가 이미 파일에 있다. FastAPI는 등록 순서대로 매칭하므로 `/characters/search`·`/characters`를 `{character_id}` 라우트보다 **위에** 배치한다.

- [ ] **Step 6: 통과 + 전체 확인**

Run: `uv run pytest`
Expected: 전체 PASS (46 + 신규 5 = 51)

- [ ] **Step 7: 커밋**

```bash
git add app/api/schemas/character_list.py app/services/character app/api/routes/characters.py tests/routes/test_characters_list.py
git commit -m "feat: 캐릭터 목록·검색 API

Co-Authored-By: Claude Fable 5 <noreply@anthropic.com>"
```

---

### Task 5: 팔로우 / 팔로잉 목록

`POST·DELETE /characters/{id}/follow`, `GET /members/me/following`. total_follower 캐시를 함께 갱신한다.

**Files:**
- Create: `app/api/routes/follows.py`, `app/api/schemas/follow.py`, `app/services/character/follow.py`
- Modify: `app/api/router.py`, `app/services/character/__init__.py`
- Test: `tests/routes/test_follow.py`

- [ ] **Step 1: 실패 테스트**

`tests/routes/test_follow.py`:

```python
from app.models.character.character import Character
from app.models.member.member import Member
from app.services.auth import create_access_token


def _auth(mid):
    return {"Authorization": f"Bearer {create_access_token(mid)}"}


async def _seed(db):
    db.add(Member(id=1, status="active"))
    db.add(Character(id=10, voice_id=9, name="Vivian", total_follower=5))
    await db.flush()


async def test_follow_then_unfollow(client, db):
    await _seed(db)

    r = await client.post("/api/v1/characters/10/follow", headers=_auth(1))
    assert r.status_code == 200
    assert r.json() == {"character_id": 10, "following": True, "follower_count": 6}

    # 멱등: 재요청해도 중복 생성 없음
    r2 = await client.post("/api/v1/characters/10/follow", headers=_auth(1))
    assert r2.json()["follower_count"] == 6

    r3 = await client.delete("/api/v1/characters/10/follow", headers=_auth(1))
    assert r3.json() == {"character_id": 10, "following": False, "follower_count": 5}


async def test_follow_requires_auth(client, db):
    await _seed(db)
    r = await client.post("/api/v1/characters/10/follow")
    assert r.status_code == 401


async def test_follow_missing_character_404(client, db):
    db.add(Member(id=1, status="active"))
    await db.flush()
    r = await client.post("/api/v1/characters/999/follow", headers=_auth(1))
    assert r.status_code == 404


async def test_following_list(client, db):
    await _seed(db)
    await client.post("/api/v1/characters/10/follow", headers=_auth(1))
    r = await client.get("/api/v1/members/me/following", headers=_auth(1))
    assert r.status_code == 200
    assert [c["id"] for c in r.json()["characters"]] == [10]
```

- [ ] **Step 2: 실패 확인**

Run: `uv run pytest tests/routes/test_follow.py -v`
Expected: FAIL — 404

- [ ] **Step 3: 스키마**

`app/api/schemas/follow.py`:

```python
from pydantic import BaseModel


class FollowResponse(BaseModel):
    character_id: int
    following: bool
    follower_count: int
```

- [ ] **Step 4: 서비스**

`app/services/character/follow.py`:

```python
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.character.character import Character
from app.models.character.character_follow import CharacterFollow


async def follow(db: AsyncSession, *, member_id: int, character_id: int) -> int | None:
    """팔로우 (멱등). 갱신된 follower_count 반환, 캐릭터 없으면 None."""
    character = await db.get(Character, character_id)
    if character is None:
        return None
    exists = await db.scalar(
        select(CharacterFollow.id).where(
            CharacterFollow.member_id == member_id,
            CharacterFollow.character_id == character_id,
        )
    )
    if exists is None:
        db.add(CharacterFollow(member_id=member_id, character_id=character_id))
        await db.flush()
    return await _recount(db, character)


async def unfollow(db: AsyncSession, *, member_id: int, character_id: int) -> int | None:
    character = await db.get(Character, character_id)
    if character is None:
        return None
    row = await db.scalar(
        select(CharacterFollow).where(
            CharacterFollow.member_id == member_id,
            CharacterFollow.character_id == character_id,
        )
    )
    if row is not None:
        await db.delete(row)
        await db.flush()
    return await _recount(db, character)


async def _recount(db: AsyncSession, character: Character) -> int:
    count = await db.scalar(
        select(func.count(CharacterFollow.id)).where(
            CharacterFollow.character_id == character.id
        )
    )
    character.total_follower = int(count or 0)
    await db.flush()
    return character.total_follower


async def list_following(db: AsyncSession, member_id: int) -> list[Character]:
    stmt = (
        select(Character)
        .join(CharacterFollow, CharacterFollow.character_id == Character.id)
        .where(CharacterFollow.member_id == member_id)
        .order_by(CharacterFollow.id.desc())
    )
    return list(await db.scalars(stmt))
```

`app/services/character/__init__.py`에 `follow`, `unfollow`, `list_following` 재수출 추가.

- [ ] **Step 5: 라우트**

`app/api/routes/follows.py`:

```python
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_required_member_id
from app.api.schemas.character_list import CharacterCard, CharacterListResponse
from app.api.schemas.follow import FollowResponse
from app.db.session import get_db
from app.services.character import follow, list_following, unfollow

router = APIRouter(prefix="/api/v1", tags=["follows"])


@router.post("/characters/{character_id}/follow", response_model=FollowResponse)
async def follow_character(
    character_id: int,
    db: AsyncSession = Depends(get_db),
    member_id: int = Depends(get_required_member_id),
):
    count = await follow(db, member_id=member_id, character_id=character_id)
    if count is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="캐릭터를 찾을 수 없습니다.")
    await db.commit()
    return FollowResponse(character_id=character_id, following=True, follower_count=count)


@router.delete("/characters/{character_id}/follow", response_model=FollowResponse)
async def unfollow_character(
    character_id: int,
    db: AsyncSession = Depends(get_db),
    member_id: int = Depends(get_required_member_id),
):
    count = await unfollow(db, member_id=member_id, character_id=character_id)
    if count is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="캐릭터를 찾을 수 없습니다.")
    await db.commit()
    return FollowResponse(character_id=character_id, following=False, follower_count=count)


@router.get("/members/me/following", response_model=CharacterListResponse)
async def my_following(
    db: AsyncSession = Depends(get_db),
    member_id: int = Depends(get_required_member_id),
):
    rows = await list_following(db, member_id)
    # CharacterCard.from_model은 Task 4에서 승격됨 (introduce→description, total_follower→follower_count, is_online→online)
    cards = [CharacterCard.from_model(c) for c in rows]
    return CharacterListResponse(characters=cards, next_cursor=None)
```

`app/api/router.py`에 follows 라우터 추가.

- [ ] **Step 6: 통과 + 전체 확인**

Run: `uv run pytest`
Expected: 전체 PASS (51 + 신규 5 = 56)

- [ ] **Step 7: 커밋**

```bash
git add app/api/routes/follows.py app/api/schemas/follow.py app/services/character/follow.py app/services/character/__init__.py app/api/router.py tests/routes/test_follow.py
git commit -m "feat: 팔로우·언팔로우·팔로잉 목록 API

Co-Authored-By: Claude Fable 5 <noreply@anthropic.com>"
```

---

### Task 6: 쇼츠 목록·좋아요

`GET /shorts`(커서 목록, liked 포함), `POST·DELETE /shorts/{id}/like`. like_count 캐시 갱신.

**Files:**
- Create: `app/api/routes/shorts.py`, `app/api/schemas/shorts.py`, `app/services/shorts/__init__.py`, `app/services/shorts/service.py`
- Modify: `app/api/router.py`
- Test: `tests/routes/test_shorts_api.py`

- [ ] **Step 1: 실패 테스트**

`tests/routes/test_shorts_api.py`:

```python
from app.models.character.character import Character
from app.models.media.media import Media
from app.models.member.member import Member
from app.models.shorts.shorts import Shorts
from app.services.auth import create_access_token


def _auth(mid):
    return {"Authorization": f"Bearer {create_access_token(mid)}"}


async def _seed(db):
    db.add(Member(id=1, status="active"))
    db.add(Character(id=1, voice_id=9, name="Vivian", handle="vivian_ai"))
    db.add(Media(id=1, media_type="video"))
    db.add(Shorts(id=100, character_id=1, media_id=1, caption="오늘 밤", sound="Midnight", like_count=3))
    await db.flush()


async def test_list_shorts_anonymous(client, db):
    await _seed(db)
    r = await client.get("/api/v1/shorts?limit=10")
    assert r.status_code == 200
    item = r.json()["shorts"][0]
    assert item["id"] == 100
    assert item["character_name"] == "Vivian"
    assert item["like_count"] == 3
    assert item["liked"] is False


async def test_like_then_unlike(client, db):
    await _seed(db)
    r = await client.post("/api/v1/shorts/100/like", headers=_auth(1))
    assert r.json() == {"liked": True, "like_count": 4}

    # 목록의 liked 반영
    listed = (await client.get("/api/v1/shorts", headers=_auth(1))).json()["shorts"][0]
    assert listed["liked"] is True

    r2 = await client.delete("/api/v1/shorts/100/like", headers=_auth(1))
    assert r2.json() == {"liked": False, "like_count": 3}


async def test_like_requires_auth(client, db):
    await _seed(db)
    r = await client.post("/api/v1/shorts/100/like")
    assert r.status_code == 401


async def test_like_missing_shorts_404(client, db):
    db.add(Member(id=1, status="active"))
    await db.flush()
    r = await client.post("/api/v1/shorts/999/like", headers=_auth(1))
    assert r.status_code == 404
```

- [ ] **Step 2: 실패 확인**

Run: `uv run pytest tests/routes/test_shorts_api.py -v`
Expected: FAIL — 404

- [ ] **Step 3: 스키마**

`app/api/schemas/shorts.py`:

```python
from typing import Optional

from pydantic import BaseModel


class ShortsItem(BaseModel):
    id: int
    character_id: int
    character_name: Optional[str]
    handle: Optional[str]
    caption: Optional[str]
    sound: Optional[str]
    media_id: int
    like_count: int
    comment_count: int
    liked: bool


class ShortsListResponse(BaseModel):
    shorts: list[ShortsItem]
    next_cursor: Optional[str] = None


class LikeResponse(BaseModel):
    liked: bool
    like_count: int
```

- [ ] **Step 4: 서비스**

`app/services/shorts/__init__.py`:

```python
from app.services.shorts.service import get_shorts, liked_shorts_ids, like_shorts, unlike_shorts

__all__ = ["get_shorts", "liked_shorts_ids", "like_shorts", "unlike_shorts"]
```

`app/services/shorts/service.py`:

> **개정(Task 5 교훈 반영):** like_count는 델타 캐시다. 테스트가 `like_count=3` 시드(shorts_like 행 0개)에서 좋아요 후 4를 기대하므로 **재계산이 아니라 원자적 델타 UPDATE**를 써야 한다(시드값 보존 + 동시 좋아요 드리프트 방지). Task 5 follow와 동일 패턴.

```python
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models.shorts.shorts import Shorts
from app.models.shorts.shorts_like import ShortsLike
from app.services.common.cursor import encode_cursor


async def get_shorts(
    db: AsyncSession, *, cursor_id: int | None = None, limit: int = 20
) -> tuple[list[Shorts], str | None]:
    stmt = select(Shorts).options(selectinload(Shorts.character)).order_by(Shorts.id.desc())
    if cursor_id is not None:
        stmt = stmt.where(Shorts.id < cursor_id)
    stmt = stmt.limit(limit + 1)
    rows = list(await db.scalars(stmt))
    next_cursor = None
    if len(rows) > limit:
        rows = rows[:limit]
        next_cursor = encode_cursor({"id": rows[-1].id})
    return rows, next_cursor


async def liked_shorts_ids(db: AsyncSession, member_id: int, ids: list[int]) -> set[int]:
    if not ids:
        return set()
    rows = await db.execute(
        select(ShortsLike.shorts_id).where(
            ShortsLike.member_id == member_id, ShortsLike.shorts_id.in_(ids)
        )
    )
    return set(rows.scalars().all())


async def like_shorts(db: AsyncSession, *, member_id: int, shorts_id: int) -> int | None:
    shorts = await db.get(Shorts, shorts_id)
    if shorts is None:
        return None
    exists = await db.scalar(
        select(ShortsLike.id).where(
            ShortsLike.member_id == member_id, ShortsLike.shorts_id == shorts_id
        )
    )
    if exists is None:
        db.add(ShortsLike(member_id=member_id, shorts_id=shorts_id))
        await db.flush()
        await db.execute(
            update(Shorts)
            .where(Shorts.id == shorts_id)
            .values(like_count=func.coalesce(Shorts.like_count, 0) + 1)
        )
        await db.flush()
    return await _like_count(db, shorts_id)


async def unlike_shorts(db: AsyncSession, *, member_id: int, shorts_id: int) -> int | None:
    shorts = await db.get(Shorts, shorts_id)
    if shorts is None:
        return None
    row = await db.scalar(
        select(ShortsLike).where(
            ShortsLike.member_id == member_id, ShortsLike.shorts_id == shorts_id
        )
    )
    if row is not None:
        await db.delete(row)
        await db.flush()
        await db.execute(
            update(Shorts)
            .where(Shorts.id == shorts_id)
            .values(like_count=func.coalesce(Shorts.like_count, 0) - 1)
        )
        await db.flush()
    return await _like_count(db, shorts_id)


async def _like_count(db: AsyncSession, shorts_id: int) -> int:
    # 원자적 UPDATE 후 ORM 객체는 stale이므로 재조회 + coalesce
    val = await db.scalar(select(Shorts.like_count).where(Shorts.id == shorts_id))
    return int(val or 0)
```

- [ ] **Step 5: 라우트 + 등록**

`app/api/routes/shorts.py`:

```python
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_optional_member_id, get_required_member_id
from app.api.schemas.shorts import LikeResponse, ShortsItem, ShortsListResponse
from app.db.session import get_db
from app.services.common.cursor import decode_cursor
from app.services.shorts import get_shorts, like_shorts, liked_shorts_ids, unlike_shorts

router = APIRouter(prefix="/api/v1", tags=["shorts"])


@router.get("/shorts", response_model=ShortsListResponse)
async def list_shorts(
    cursor: str | None = None,
    limit: Annotated[int, Query(ge=1, le=50)] = 20,
    db: AsyncSession = Depends(get_db),
    member_id: int | None = Depends(get_optional_member_id),
):
    cursor_id = decode_cursor(cursor)["id"] if cursor else None
    rows, next_cursor = await get_shorts(db, cursor_id=cursor_id, limit=limit)
    liked = await liked_shorts_ids(db, member_id, [s.id for s in rows]) if member_id else set()
    items = [
        ShortsItem(
            id=s.id,
            character_id=s.character_id,
            character_name=s.character.name if s.character else None,
            handle=s.character.handle if s.character else None,
            caption=s.caption,
            sound=s.sound,
            media_id=s.media_id,
            like_count=s.like_count,
            comment_count=s.comment_count,
            liked=s.id in liked,
        )
        for s in rows
    ]
    return ShortsListResponse(shorts=items, next_cursor=next_cursor)


@router.post("/shorts/{shorts_id}/like", response_model=LikeResponse)
async def like(
    shorts_id: int,
    db: AsyncSession = Depends(get_db),
    member_id: int = Depends(get_required_member_id),
):
    count = await like_shorts(db, member_id=member_id, shorts_id=shorts_id)
    if count is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="쇼츠를 찾을 수 없습니다.")
    await db.commit()
    return LikeResponse(liked=True, like_count=count)


@router.delete("/shorts/{shorts_id}/like", response_model=LikeResponse)
async def unlike(
    shorts_id: int,
    db: AsyncSession = Depends(get_db),
    member_id: int = Depends(get_required_member_id),
):
    count = await unlike_shorts(db, member_id=member_id, shorts_id=shorts_id)
    if count is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="쇼츠를 찾을 수 없습니다.")
    await db.commit()
    return LikeResponse(liked=False, like_count=count)
```

`app/api/router.py`에 shorts 라우터 추가.

- [ ] **Step 6: 통과 + 전체 확인**

Run: `uv run pytest`
Expected: 전체 PASS (56 + 신규 5 = 61)

- [ ] **Step 7: 커밋**

```bash
git add app/api/routes/shorts.py app/api/schemas/shorts.py app/services/shorts app/api/router.py tests/routes/test_shorts_api.py
git commit -m "feat: 쇼츠 목록·좋아요 API

Co-Authored-By: Claude Fable 5 <noreply@anthropic.com>"
```

---

### Task 7: 프로필 갤러리 목록·좋아요

`GET /characters/{id}/gallery`(게시글 목록, 사진 배열·liked 포함), `POST·DELETE /gallery/{id}/like`.

**Files:**
- Create: `app/api/routes/gallery.py`, `app/api/schemas/gallery.py`, `app/services/gallery/__init__.py`, `app/services/gallery/service.py`
- Modify: `app/api/router.py`
- Test: `tests/routes/test_gallery_api.py`

- [ ] **Step 1: 실패 테스트**

`tests/routes/test_gallery_api.py`:

```python
from app.models.character.character import Character
from app.models.gallery.gallery import Gallery
from app.models.gallery.gallery_like import GalleryLike
from app.models.gallery.gallery_media import GalleryMedia
from app.models.media.media import Media
from app.models.member.member import Member
from app.services.auth import create_access_token


def _auth(mid):
    return {"Authorization": f"Bearer {create_access_token(mid)}"}


async def _seed(db):
    db.add(Member(id=1, status="active"))
    db.add(Character(id=1, voice_id=9, name="Vivian"))
    db.add(Media(id=1, media_type="image"))
    db.add(Media(id=2, media_type="image"))
    db.add(Gallery(id=50, character_id=1, caption="오늘의 나"))
    db.add(GalleryMedia(id=1, gallery_id=50, media_id=1, content_order=0))
    db.add(GalleryMedia(id=2, gallery_id=50, media_id=2, content_order=1))
    await db.flush()


async def test_gallery_lists_posts_with_photos(client, db):
    await _seed(db)
    r = await client.get("/api/v1/characters/1/gallery")
    assert r.status_code == 200
    item = r.json()["items"][0]
    assert item["id"] == 50
    assert item["caption"] == "오늘의 나"
    assert item["media_ids"] == [1, 2]  # content_order 순
    assert item["liked"] is False
    assert item["like_count"] == 0


async def test_gallery_like_flow(client, db):
    await _seed(db)
    r = await client.post("/api/v1/gallery/50/like", headers=_auth(1))
    assert r.json() == {"liked": True, "like_count": 1}
    item = (await client.get("/api/v1/characters/1/gallery", headers=_auth(1))).json()["items"][0]
    assert item["liked"] is True and item["like_count"] == 1
    r2 = await client.delete("/api/v1/gallery/50/like", headers=_auth(1))
    assert r2.json() == {"liked": False, "like_count": 0}


async def test_gallery_like_missing_404(client, db):
    db.add(Member(id=1, status="active"))
    await db.flush()
    r = await client.post("/api/v1/gallery/999/like", headers=_auth(1))
    assert r.status_code == 404
```

- [ ] **Step 2: 실패 확인**

Run: `uv run pytest tests/routes/test_gallery_api.py -v`
Expected: FAIL — 404

- [ ] **Step 3: 스키마**

`app/api/schemas/gallery.py`:

```python
from typing import Optional

from pydantic import BaseModel

from app.api.schemas.shorts import LikeResponse  # 재사용

__all__ = ["GalleryItem", "GalleryListResponse", "LikeResponse"]


class GalleryItem(BaseModel):
    id: int
    caption: Optional[str]
    media_ids: list[int]
    like_count: int
    liked: bool


class GalleryListResponse(BaseModel):
    items: list[GalleryItem]
    next_cursor: Optional[str] = None
```

- [ ] **Step 4: 서비스**

`app/services/gallery/__init__.py`:

```python
from app.services.gallery.service import (
    get_galleries,
    like_gallery,
    liked_gallery_ids,
    unlike_gallery,
)

__all__ = ["get_galleries", "like_gallery", "liked_gallery_ids", "unlike_gallery"]
```

`app/services/gallery/service.py`:

```python
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models.gallery.gallery import Gallery
from app.models.gallery.gallery_like import GalleryLike
from app.models.gallery.gallery_media import GalleryMedia
from app.services.common.cursor import encode_cursor


async def get_galleries(
    db: AsyncSession, *, character_id: int, cursor_id: int | None = None, limit: int = 20
) -> tuple[list[Gallery], dict[int, int], str | None]:
    stmt = (
        select(Gallery)
        .options(selectinload(Gallery.media_links))
        .where(Gallery.character_id == character_id)
        .order_by(Gallery.id.desc())
    )
    if cursor_id is not None:
        stmt = stmt.where(Gallery.id < cursor_id)
    stmt = stmt.limit(limit + 1)
    rows = list(await db.scalars(stmt))
    next_cursor = None
    if len(rows) > limit:
        rows = rows[:limit]
        next_cursor = encode_cursor({"id": rows[-1].id})

    like_counts: dict[int, int] = {}
    if rows:
        result = await db.execute(
            select(GalleryLike.gallery_id, func.count(GalleryLike.id))
            .where(GalleryLike.gallery_id.in_([g.id for g in rows]))
            .group_by(GalleryLike.gallery_id)
        )
        like_counts = {gid: cnt for gid, cnt in result.all()}
    return rows, like_counts, next_cursor


async def liked_gallery_ids(db: AsyncSession, member_id: int, ids: list[int]) -> set[int]:
    if not ids:
        return set()
    rows = await db.execute(
        select(GalleryLike.gallery_id).where(
            GalleryLike.member_id == member_id, GalleryLike.gallery_id.in_(ids)
        )
    )
    return set(rows.scalars().all())


def media_ids_in_order(gallery: Gallery) -> list[int]:
    links = sorted(gallery.media_links, key=lambda m: m.content_order or 0)
    return [m.media_id for m in links]


async def like_gallery(db: AsyncSession, *, member_id: int, gallery_id: int) -> int | None:
    gallery = await db.get(Gallery, gallery_id)
    if gallery is None:
        return None
    exists = await db.scalar(
        select(GalleryLike.id).where(
            GalleryLike.member_id == member_id, GalleryLike.gallery_id == gallery_id
        )
    )
    if exists is None:
        db.add(GalleryLike(member_id=member_id, gallery_id=gallery_id))
        await db.flush()
    return await _count(db, gallery_id)


async def unlike_gallery(db: AsyncSession, *, member_id: int, gallery_id: int) -> int | None:
    gallery = await db.get(Gallery, gallery_id)
    if gallery is None:
        return None
    row = await db.scalar(
        select(GalleryLike).where(
            GalleryLike.member_id == member_id, GalleryLike.gallery_id == gallery_id
        )
    )
    if row is not None:
        await db.delete(row)
        await db.flush()
    return await _count(db, gallery_id)


async def _count(db: AsyncSession, gallery_id: int) -> int:
    count = await db.scalar(
        select(func.count(GalleryLike.id)).where(GalleryLike.gallery_id == gallery_id)
    )
    return int(count or 0)
```

(참고: gallery에는 like_count 캐시 컬럼이 없으므로 매 조회 시 집계한다 — 프로필 하단 페이지네이션 부하는 낮아 허용. 쇼츠와 달리 캐시 불필요.)

- [ ] **Step 5: 라우트 + 등록**

`app/api/routes/gallery.py`:

```python
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_optional_member_id, get_required_member_id
from app.api.schemas.gallery import GalleryItem, GalleryListResponse, LikeResponse
from app.db.session import get_db
from app.services.common.cursor import decode_cursor
from app.services.gallery import get_galleries, like_gallery, liked_gallery_ids, unlike_gallery
from app.services.gallery.service import media_ids_in_order

router = APIRouter(prefix="/api/v1", tags=["gallery"])


@router.get("/characters/{character_id}/gallery", response_model=GalleryListResponse)
async def list_gallery(
    character_id: int,
    cursor: str | None = None,
    limit: Annotated[int, Query(ge=1, le=50)] = 20,
    db: AsyncSession = Depends(get_db),
    member_id: int | None = Depends(get_optional_member_id),
):
    cursor_id = decode_cursor(cursor)["id"] if cursor else None
    rows, like_counts, next_cursor = await get_galleries(
        db, character_id=character_id, cursor_id=cursor_id, limit=limit
    )
    liked = await liked_gallery_ids(db, member_id, [g.id for g in rows]) if member_id else set()
    items = [
        GalleryItem(
            id=g.id,
            caption=g.caption,
            media_ids=media_ids_in_order(g),
            like_count=like_counts.get(g.id, 0),
            liked=g.id in liked,
        )
        for g in rows
    ]
    return GalleryListResponse(items=items, next_cursor=next_cursor)


@router.post("/gallery/{gallery_id}/like", response_model=LikeResponse)
async def like(
    gallery_id: int,
    db: AsyncSession = Depends(get_db),
    member_id: int = Depends(get_required_member_id),
):
    count = await like_gallery(db, member_id=member_id, gallery_id=gallery_id)
    if count is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="갤러리를 찾을 수 없습니다.")
    await db.commit()
    return LikeResponse(liked=True, like_count=count)


@router.delete("/gallery/{gallery_id}/like", response_model=LikeResponse)
async def unlike(
    gallery_id: int,
    db: AsyncSession = Depends(get_db),
    member_id: int = Depends(get_required_member_id),
):
    count = await unlike_gallery(db, member_id=member_id, gallery_id=gallery_id)
    if count is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="갤러리를 찾을 수 없습니다.")
    await db.commit()
    return LikeResponse(liked=False, like_count=count)
```

`app/api/router.py`에 gallery 라우터 추가.

- [ ] **Step 6: 통과 + 전체 확인**

Run: `uv run pytest`
Expected: 전체 PASS (61 + 신규 3 = 64)

- [ ] **Step 7: 커밋**

```bash
git add app/api/routes/gallery.py app/api/schemas/gallery.py app/services/gallery app/api/router.py tests/routes/test_gallery_api.py
git commit -m "feat: 프로필 갤러리 목록·좋아요 API

Co-Authored-By: Claude Fable 5 <noreply@anthropic.com>"
```

---

### Task 8: 대화 목록·통합 로그·통화 라이프사이클

`GET /conversations`(대화 목록, urgent 포함), `GET /conversations/{character_id}/messages`(채팅+통화 마커 통합 로그, 커서), `POST /conversations/{character_id}/calls`(통화 시작 → call_start 마커), `POST /calls/{id}/end`(종료 → call_end 마커). 메시지 전송 자체(POST /api/chat)는 Phase B.

**Files:**
- Create: `app/api/routes/conversations.py`, `app/api/schemas/conversation.py`, `app/services/conversation/__init__.py`, `app/services/conversation/service.py`
- Modify: `app/api/router.py`
- Test: `tests/routes/test_conversations_api.py`

- [ ] **Step 1: 실패 테스트**

`tests/routes/test_conversations_api.py`:

```python
from datetime import datetime, timezone

from app.models.character.character import Character
from app.models.chatting.chatting_history import ChattingHistory
from app.models.chatting.chatting_room import ChattingRoom
from app.models.member.member import Member
from app.models.member.member_character import MemberCharacter
from app.services.auth import create_access_token


def _auth(mid):
    return {"Authorization": f"Bearer {create_access_token(mid)}"}


async def _room(db):
    db.add(Member(id=1, status="active"))
    db.add(Character(id=1, voice_id=9, name="Vivian", handle="vivian_ai"))
    db.add(MemberCharacter(id=1, member_id=1, character_id=1))
    db.add(ChattingRoom(id=1, member_character_id=1, member_id=1, character_id=1))
    await db.flush()


async def test_messages_time_ordered(client, db):
    await _room(db)
    db.add(ChattingHistory(id=1, chatting_room_id=1, sender_type="user", message_type="text",
                           content="안녕", created_at=datetime(2026, 7, 8, 12, 0, tzinfo=timezone.utc)))
    db.add(ChattingHistory(id=2, chatting_room_id=1, sender_type="character", message_type="text",
                           content="반가워", created_at=datetime(2026, 7, 8, 12, 1, tzinfo=timezone.utc)))
    await db.flush()

    r = await client.get("/api/v1/conversations/1/messages", headers=_auth(1))
    assert r.status_code == 200
    msgs = r.json()["messages"]
    assert [m["content"] for m in msgs] == ["안녕", "반가워"]
    assert msgs[0]["role"] == "user"


async def test_call_lifecycle_writes_markers(client, db):
    await _room(db)

    started = await client.post("/api/v1/conversations/1/calls", headers=_auth(1))
    assert started.status_code == 201
    call_id = started.json()["call_id"]
    assert started.json()["status"] == "active"

    ended = await client.post(f"/api/v1/calls/{call_id}/end", headers=_auth(1))
    assert ended.status_code == 200
    assert ended.json()["status"] == "ended"

    # 로그에 call_start / call_end 마커가 시간순으로 존재
    msgs = (await client.get("/api/v1/conversations/1/messages", headers=_auth(1))).json()["messages"]
    types = [m["message_type"] for m in msgs]
    assert "call_start" in types and "call_end" in types


async def test_conversations_list(client, db):
    await _room(db)
    db.add(ChattingHistory(id=1, chatting_room_id=1, sender_type="character", message_type="text",
                           content="영상통화를 요청했어요",
                           created_at=datetime(2026, 7, 8, 12, 0, tzinfo=timezone.utc)))
    await db.flush()
    r = await client.get("/api/v1/conversations", headers=_auth(1))
    assert r.status_code == 200
    conv = r.json()["conversations"][0]
    assert conv["character_id"] == 1
    assert conv["character_name"] == "Vivian"
    assert conv["preview"] == "영상통화를 요청했어요"


async def test_messages_requires_auth(client, db):
    await _room(db)
    r = await client.get("/api/v1/conversations/1/messages")
    assert r.status_code == 401
```

- [ ] **Step 2: 실패 확인**

Run: `uv run pytest tests/routes/test_conversations_api.py -v`
Expected: FAIL — 404/401

- [ ] **Step 3: 스키마**

`app/api/schemas/conversation.py`:

```python
from datetime import datetime
from typing import Optional

from pydantic import BaseModel


class ConversationRow(BaseModel):
    character_id: int
    character_name: Optional[str]
    handle: Optional[str]
    preview: Optional[str]
    last_message_at: Optional[datetime]
    urgent: bool


class ConversationListResponse(BaseModel):
    conversations: list[ConversationRow]


class MessageItem(BaseModel):
    id: int
    role: Optional[str]
    message_type: Optional[str]
    content: Optional[str]
    call_id: Optional[int]
    created_at: datetime


class MessageListResponse(BaseModel):
    messages: list[MessageItem]
    next_cursor: Optional[str] = None


class CallResponse(BaseModel):
    call_id: int
    status: str
    started_at: datetime
    ended_at: Optional[datetime] = None
```

- [ ] **Step 4: 서비스**

`app/services/conversation/__init__.py`:

```python
from app.services.conversation.service import (
    end_call,
    list_conversations,
    list_messages,
    start_call,
)

__all__ = ["end_call", "list_conversations", "list_messages", "start_call"]
```

`app/services/conversation/service.py`:

```python
from datetime import datetime, timezone

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models.chatting.chatting_history import ChattingHistory
from app.models.chatting.chatting_room import ChattingRoom
from app.models.video.video_chatting import VideoChatting


async def _room_for(db: AsyncSession, member_id: int, character_id: int) -> ChattingRoom | None:
    return await db.scalar(
        select(ChattingRoom).where(
            ChattingRoom.member_id == member_id,
            ChattingRoom.character_id == character_id,
        )
    )


async def list_conversations(db: AsyncSession, member_id: int) -> list[dict]:
    rooms = list(
        await db.scalars(
            select(ChattingRoom)
            .options(selectinload(ChattingRoom.character))
            .where(ChattingRoom.member_id == member_id)
        )
    )
    out = []
    for room in rooms:
        last = await db.scalar(
            select(ChattingHistory)
            .where(ChattingHistory.chatting_room_id == room.id)
            .order_by(ChattingHistory.created_at.desc())
            .limit(1)
        )
        pending_call = await db.scalar(
            select(VideoChatting.id).where(
                VideoChatting.member_id == member_id,
                VideoChatting.character_id == room.character_id,
                VideoChatting.status == "requested",
            )
        )
        out.append(
            {
                "character_id": room.character_id,
                "character_name": room.character.name if room.character else None,
                "handle": room.character.handle if room.character else None,
                "preview": last.content if last else None,
                "last_message_at": last.created_at if last else None,
                "urgent": pending_call is not None,
            }
        )
    out.sort(key=lambda c: (c["last_message_at"] is not None, c["last_message_at"] or datetime.min.replace(tzinfo=timezone.utc)), reverse=True)
    return out


async def list_messages(
    db: AsyncSession, *, member_id: int, character_id: int, limit: int = 30
) -> list[ChattingHistory]:
    room = await _room_for(db, member_id, character_id)
    if room is None:
        return []
    return list(
        await db.scalars(
            select(ChattingHistory)
            .where(ChattingHistory.chatting_room_id == room.id)
            .order_by(ChattingHistory.created_at, ChattingHistory.id)
            .limit(limit)
        )
    )


async def start_call(db: AsyncSession, *, member_id: int, character_id: int) -> VideoChatting:
    room = await _room_for(db, member_id, character_id)
    if room is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="대화방을 찾을 수 없습니다.")
    call = VideoChatting(
        member_character_id=room.member_character_id,
        member_id=member_id,
        character_id=character_id,
        started_at=datetime.now(timezone.utc),
        status="active",
    )
    db.add(call)
    await db.flush()
    db.add(
        ChattingHistory(
            chatting_room_id=room.id,
            video_chatting_id=call.id,
            sender_type="system",
            message_type="call_start",
        )
    )
    await db.flush()
    return call


async def end_call(db: AsyncSession, *, member_id: int, call_id: int) -> VideoChatting:
    call = await db.get(VideoChatting, call_id)
    if call is None or call.member_id != member_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="통화를 찾을 수 없습니다.")
    call.ended_at = datetime.now(timezone.utc)
    call.status = "ended"
    room = await _room_for(db, member_id, call.character_id)
    if room is not None:
        db.add(
            ChattingHistory(
                chatting_room_id=room.id,
                video_chatting_id=call.id,
                sender_type="system",
                message_type="call_end",
            )
        )
    await db.flush()
    return call
```

- [ ] **Step 5: 라우트 + 등록**

`app/api/routes/conversations.py`:

```python
from typing import Annotated

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_required_member_id
from app.api.schemas.conversation import (
    CallResponse,
    ConversationListResponse,
    ConversationRow,
    MessageItem,
    MessageListResponse,
)
from app.db.session import get_db
from app.services.conversation import end_call, list_conversations, list_messages, start_call

router = APIRouter(prefix="/api/v1", tags=["conversations"])

_ROLE = {"user": "user", "character": "character", "system": "system"}


@router.get("/conversations", response_model=ConversationListResponse)
async def conversations(
    db: AsyncSession = Depends(get_db),
    member_id: int = Depends(get_required_member_id),
):
    rows = await list_conversations(db, member_id)
    return ConversationListResponse(conversations=[ConversationRow(**r) for r in rows])


@router.get("/conversations/{character_id}/messages", response_model=MessageListResponse)
async def messages(
    character_id: int,
    limit: Annotated[int, Query(ge=1, le=100)] = 30,
    db: AsyncSession = Depends(get_db),
    member_id: int = Depends(get_required_member_id),
):
    rows = await list_messages(db, member_id=member_id, character_id=character_id, limit=limit)
    items = [
        MessageItem(
            id=m.id,
            role=m.sender_type,
            message_type=m.message_type,
            content=m.content,
            call_id=m.video_chatting_id,
            created_at=m.created_at,
        )
        for m in rows
    ]
    return MessageListResponse(messages=items, next_cursor=None)


@router.post(
    "/conversations/{character_id}/calls",
    response_model=CallResponse,
    status_code=status.HTTP_201_CREATED,
)
async def start(
    character_id: int,
    db: AsyncSession = Depends(get_db),
    member_id: int = Depends(get_required_member_id),
):
    call = await start_call(db, member_id=member_id, character_id=character_id)
    await db.commit()
    return CallResponse(call_id=call.id, status=call.status, started_at=call.started_at)


@router.post("/calls/{call_id}/end", response_model=CallResponse)
async def end(
    call_id: int,
    db: AsyncSession = Depends(get_db),
    member_id: int = Depends(get_required_member_id),
):
    call = await end_call(db, member_id=member_id, call_id=call_id)
    await db.commit()
    return CallResponse(
        call_id=call.id, status=call.status, started_at=call.started_at, ended_at=call.ended_at
    )
```

`app/api/router.py`에 conversations 라우터 추가.

- [ ] **Step 6: 통과 + 전체 확인**

Run: `uv run pytest`
Expected: 전체 PASS (64 + 신규 5 = 69)

- [ ] **Step 7: 커밋**

```bash
git add app/api/routes/conversations.py app/api/schemas/conversation.py app/services/conversation app/api/router.py tests/routes/test_conversations_api.py
git commit -m "feat: 대화 목록·통합 로그·통화 라이프사이클 API

Co-Authored-By: Claude Fable 5 <noreply@anthropic.com>"
```

---

### Task 9: 크레딧 조회

`GET /members/me/credits`(잔액), `GET /credits/packages`(패키지 목록), `GET /members/me/payments`(충전·사용 내역).

**Files:**
- Create: `app/api/routes/credits.py`, `app/api/schemas/credit.py`, `app/services/credit/__init__.py`, `app/services/credit/service.py`
- Modify: `app/api/router.py`
- Test: `tests/routes/test_credits_api.py`

- [ ] **Step 1: 실패 테스트**

`tests/routes/test_credits_api.py`:

```python
from app.models.credit.credit_history import CreditHistory
from app.models.credit.credit_package import CreditPackage
from app.models.credit.user_credit import UserCredit
from app.models.member.member import Member
from app.services.auth import create_access_token


def _auth(mid):
    return {"Authorization": f"Bearer {create_access_token(mid)}"}


async def test_credit_balance(client, db):
    db.add(Member(id=1, status="active"))
    db.add(UserCredit(id=1, user_id=1, paid_credit=2000, free_credit=400, total_credit=2400))
    await db.flush()
    r = await client.get("/api/v1/members/me/credits", headers=_auth(1))
    assert r.status_code == 200
    assert r.json() == {"balance": 2400, "paid_credit": 2000, "free_credit": 400}


async def test_credit_balance_zero_when_no_row(client, db):
    db.add(Member(id=1, status="active"))
    await db.flush()
    r = await client.get("/api/v1/members/me/credits", headers=_auth(1))
    assert r.json()["balance"] == 0


async def test_packages_list(client, db):
    db.add(CreditPackage(id=1, paid_credit=300, bonus_credit=30, price=3300))
    await db.flush()
    r = await client.get("/api/v1/credits/packages")
    assert r.status_code == 200
    pkg = r.json()["packages"][0]
    assert pkg["credits"] == 330  # paid + bonus
    assert pkg["price"] == 3300


async def test_payments_history(client, db):
    db.add(Member(id=1, status="active"))
    db.add(UserCredit(id=1, user_id=1, total_credit=100))
    db.add(CreditHistory(id=1, member_id=1, user_credit_id=1,
                         transaction_type="충전", change_amount=300))
    await db.flush()
    r = await client.get("/api/v1/members/me/payments", headers=_auth(1))
    assert r.status_code == 200
    row = r.json()["items"][0]
    assert row["transaction_type"] == "충전"
    assert row["change_amount"] == 300


async def test_credits_requires_auth(client, db):
    r = await client.get("/api/v1/members/me/credits")
    assert r.status_code == 401
```

- [ ] **Step 2: 실패 확인**

Run: `uv run pytest tests/routes/test_credits_api.py -v`
Expected: FAIL — 404/401

- [ ] **Step 3: 스키마**

`app/api/schemas/credit.py`:

```python
from typing import Optional

from pydantic import BaseModel


class BalanceResponse(BaseModel):
    balance: int
    paid_credit: int
    free_credit: int


class PackageItem(BaseModel):
    id: int
    credits: int
    price: Optional[int]


class PackageListResponse(BaseModel):
    packages: list[PackageItem]


class PaymentRow(BaseModel):
    id: int
    transaction_type: Optional[str]
    change_amount: Optional[int]


class PaymentListResponse(BaseModel):
    items: list[PaymentRow]
```

- [ ] **Step 4: 서비스**

`app/services/credit/__init__.py`:

```python
from app.services.credit.service import get_balance, list_packages, list_payments

__all__ = ["get_balance", "list_packages", "list_payments"]
```

`app/services/credit/service.py`:

```python
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.credit.credit_history import CreditHistory
from app.models.credit.credit_package import CreditPackage
from app.models.credit.user_credit import UserCredit


async def get_balance(db: AsyncSession, member_id: int) -> tuple[int, int, int]:
    row = await db.scalar(select(UserCredit).where(UserCredit.user_id == member_id))
    if row is None:
        return 0, 0, 0
    return int(row.total_credit or 0), int(row.paid_credit or 0), int(row.free_credit or 0)


async def list_packages(db: AsyncSession) -> list[CreditPackage]:
    return list(await db.scalars(select(CreditPackage).order_by(CreditPackage.id)))


async def list_payments(db: AsyncSession, member_id: int, limit: int = 50) -> list[CreditHistory]:
    return list(
        await db.scalars(
            select(CreditHistory)
            .where(CreditHistory.member_id == member_id)
            .order_by(CreditHistory.id.desc())
            .limit(limit)
        )
    )
```

- [ ] **Step 5: 라우트 + 등록**

`app/api/routes/credits.py`:

```python
from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_required_member_id
from app.api.schemas.credit import (
    BalanceResponse,
    PackageItem,
    PackageListResponse,
    PaymentListResponse,
    PaymentRow,
)
from app.db.session import get_db
from app.services.credit import get_balance, list_packages, list_payments

router = APIRouter(prefix="/api/v1", tags=["credits"])


@router.get("/members/me/credits", response_model=BalanceResponse)
async def credits_balance(
    db: AsyncSession = Depends(get_db),
    member_id: int = Depends(get_required_member_id),
):
    total, paid, free = await get_balance(db, member_id)
    return BalanceResponse(balance=total, paid_credit=paid, free_credit=free)


@router.get("/credits/packages", response_model=PackageListResponse)
async def packages(db: AsyncSession = Depends(get_db)):
    rows = await list_packages(db)
    return PackageListResponse(
        packages=[
            PackageItem(id=p.id, credits=(p.paid_credit or 0) + (p.bonus_credit or 0), price=p.price)
            for p in rows
        ]
    )


@router.get("/members/me/payments", response_model=PaymentListResponse)
async def payments(
    db: AsyncSession = Depends(get_db),
    member_id: int = Depends(get_required_member_id),
):
    rows = await list_payments(db, member_id)
    return PaymentListResponse(
        items=[
            PaymentRow(id=r.id, transaction_type=r.transaction_type, change_amount=r.change_amount)
            for r in rows
        ]
    )
```

`app/api/router.py`에 credits 라우터 추가.

- [ ] **Step 6: 통과 + 전체 확인**

Run: `uv run pytest`
Expected: 전체 PASS (69 + 신규 5 = 74)

- [ ] **Step 7: 커밋**

```bash
git add app/api/routes/credits.py app/api/schemas/credit.py app/services/credit app/api/router.py tests/routes/test_credits_api.py
git commit -m "feat: 크레딧 잔액·패키지·내역 조회 API

Co-Authored-By: Claude Fable 5 <noreply@anthropic.com>"
```

---

### Task 10: 문서 동기화 + 최종 검증

api-spec.html의 상태 배지를 갱신하고(연동됨 표기), 스모크 테스트로 앱이 실제로 뜨는지 확인한다.

**Files:**
- Modify: `docs/api-spec.html` (해당 파일이 로컬 산출물이면 상태 배지만; 원본이 scratchpad면 문서 담당자 표기)
- Modify: `docs/superpowers/specs/2026-07-07-erd-design.md` (member.email·social_account=sub 정정 1줄)

- [ ] **Step 1: 앱 임포트 + 라우트 등록 스모크 검증**

```bash
uv run python -c "from app.main import app; print('routes:', len(app.routes)); [print(r.path) for r in app.routes if getattr(r, 'path', '').startswith('/api/v1')]"
```

Expected: `/api/v1/characters`, `/api/v1/shorts`, `/api/v1/conversations`, `/api/v1/members/me/credits` 등 신규 경로가 모두 출력됨

- [ ] **Step 2: 전체 테스트 + OpenAPI 생성 확인**

```bash
uv run pytest
uv run python -c "from app.main import app; import json; json.dumps(app.openapi())" && echo "OPENAPI OK"
```

Expected: 74 passed, `OPENAPI OK`

- [ ] **Step 3: 스펙 문서 정정**

`docs/superpowers/specs/2026-07-07-erd-design.md`의 "유지 (변경 없음)" 섹션 member 항목에 한 줄 추가:

```
- Phase A 반영: member.email 컬럼 추가(마이그레이션 010), member_social_auth.social_account는 provider sub(고정 식별자)를 저장하며 UNIQUE(social_type, social_account)로 로그인 upsert 키. 이메일은 member.email에 저장.
```

- [ ] **Step 4: 커밋**

```bash
git add docs/superpowers/specs/2026-07-07-erd-design.md
git commit -m "docs: Phase A 반영 사항 스펙에 기록(member.email, social_auth upsert 키)

Co-Authored-By: Claude Fable 5 <noreply@anthropic.com>"
```

---

## Self-Review 결과

- **스펙 커버리지:** api-spec.html의 인프라-light 16개 엔드포인트 전부 태스크에 매핑됨 — 인증·세션(Task 1~3: apple/google 재작성·refresh·guest·members/me), 캐릭터(Task 4: list·search + 기존 detail), 팔로우(Task 5), 쇼츠(Task 6), 갤러리(Task 7), 대화·로그·통화(Task 8), 크레딧 조회(Task 9). chat 파이프라인·IAP·미디어 서빙은 명시적으로 Phase B로 제외.
- **숨은 선행 조건:** 로그인 DB 영속화(Task 1~2)가 나머지 FK 의존 엔드포인트의 전제임을 아키텍처와 Task 1에 명시.
- **타입 정합:** `LikeResponse`는 shorts 스키마에서 정의하고 gallery가 재사용. `CharacterCard`/`CharacterListResponse`는 characters·follows가 공유. 커서 페이로드는 `{"id": ...}`로 통일.
- **라우팅 함정:** `/characters/search`를 `/characters/{character_id}`보다 먼저 등록해야 함을 Task 4에 명시.
- **인증 규칙:** 조회는 optional(비로그인 liked=false), 쓰기·개인정보는 required(401)로 일관.
- **플레이스홀더 없음:** 모든 스텝에 실제 코드·명령·기대 출력 포함.
