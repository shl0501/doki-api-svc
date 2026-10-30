"""휴대폰 본인인증(KCP) 라우트.

핵심은 하나다. **클라이언트가 "성인이다"라고 말하는 것을 서버가 받아들이면 안 된다.**
클라이언트가 보내는 것은 인증 건 id 뿐이고, 나이·이름·성별은 포트원에 직접 물어 읽는다.
"""

from datetime import date, datetime, timezone

import pytest
from sqlalchemy import select

from app.api.routes.identity import get_identity_client
from app.config import get_settings
from app.main import app
from app.models.member.member import Member
from app.models.member.member_identity import MemberIdentity
from app.services.auth import create_access_token
from app.services.identity import is_adult
from app.services.payment.portone.errors import PortOneApiError, PortOneTransportError

STORE_ID = "store-test-0001"
IDENTITY_CHANNEL = "channel-kcp"


def _auth(mid):
    return {"Authorization": f"Bearer {create_access_token(mid)}"}


def _verified_payload(
    *, iv_id="iv_1", birth="1995-03-04", gender="MALE", status="VERIFIED"
):
    return {
        "id": iv_id,
        "status": status,
        "requestedAt": "2026-09-09T10:00:00Z",
        "verifiedAt": "2026-09-09T10:00:05Z",
        "pgTxId": "kcp_tx_1",
        "verifiedCustomer": {
            "id": "cust_1",
            "name": "홍길동",
            "operator": "SKT",
            "phoneNumber": "01012345678",
            "birthDate": birth,
            "gender": gender,
            "isForeigner": False,
            "ci": "CI-VALUE-1",
            "di": "DI-VALUE-1",
        },
    }


class StubIdentityClient:
    def __init__(self):
        self.store_id = STORE_ID
        self.channel_key = "channel-inicis"
        self.calls: list[str] = []
        self.payload = _verified_payload()
        self.error: Exception | None = None

    async def get_identity_verification(self, *, identity_verification_id):
        self.calls.append(identity_verification_id)
        if self.error is not None:
            raise self.error
        return self.payload


@pytest.fixture(autouse=True)
def identity_settings(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "portone_api_secret", "test-secret", raising=False)
    monkeypatch.setattr(settings, "portone_store_id", STORE_ID, raising=False)
    monkeypatch.setattr(
        settings, "portone_identity_channel_key", IDENTITY_CHANNEL, raising=False
    )
    return settings


@pytest.fixture
def stub():
    stub = StubIdentityClient()
    app.dependency_overrides[get_identity_client] = lambda: stub
    yield stub
    app.dependency_overrides.pop(get_identity_client, None)


async def _seed(db, mid=1):
    db.add(Member(id=mid, status="active"))
    await db.flush()


# ── 설정 ──────────────────────────────────────────────────────────


async def test_config_gives_channel_but_never_the_secret(client, db, stub):
    await _seed(db)
    response = await client.get("/api/v1/identity/config", headers=_auth(1))
    assert response.status_code == 200
    body = response.json()
    assert body == {"store_id": STORE_ID, "channel_key": IDENTITY_CHANNEL}
    assert "secret" not in response.text.lower()


async def test_config_requires_auth(client, db, stub):
    await _seed(db)
    response = await client.get("/api/v1/identity/config")
    assert response.status_code in (401, 403)


async def test_routes_are_503_when_identity_channel_is_missing(client, db, monkeypatch):
    """계약 전(채널 키 없음)에는 이 경로가 닫혀 있어야 한다."""
    await _seed(db)
    monkeypatch.setattr(
        get_settings(), "portone_identity_channel_key", "", raising=False
    )
    response = await client.get("/api/v1/identity/config", headers=_auth(1))
    assert response.status_code == 503


# ── 인증 확인 ─────────────────────────────────────────────────────


async def test_verify_reads_the_result_from_portone(client, db, stub):
    await _seed(db)
    response = await client.post(
        "/api/v1/identity/verify",
        json={"identity_verification_id": "iv_1"},
        headers=_auth(1),
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["verified"] is True
    assert body["is_adult"] is True
    assert body["birth_date"] == "1995-03-04"
    assert stub.calls == ["iv_1"]


async def test_verify_ignores_what_the_client_claims(client, db, stub):
    """생년월일을 같이 보내와도 서버는 포트원이 준 값만 쓴다."""
    await _seed(db)
    stub.payload = _verified_payload(birth="2015-01-01")  # 미성년
    response = await client.post(
        "/api/v1/identity/verify",
        json={
            "identity_verification_id": "iv_1",
            "birth_date": "1990-01-01",
            "is_adult": True,
        },
        headers=_auth(1),
    )
    assert response.status_code == 200
    body = response.json()
    assert body["is_adult"] is False
    assert body["birth_date"] == "2015-01-01"


async def test_unfinished_verification_is_rejected(client, db, stub):
    await _seed(db)
    stub.payload = _verified_payload(status="READY")
    response = await client.post(
        "/api/v1/identity/verify",
        json={"identity_verification_id": "iv_1"},
        headers=_auth(1),
    )
    assert response.status_code == 400
    assert await db.scalar(select(MemberIdentity)) is None


async def test_verification_from_another_store_is_rejected(client, db, stub):
    await _seed(db)
    stub.error = PortOneApiError(
        "IDENTITY_VERIFICATION_NOT_FOUND", "없는 건", status_code=404
    )
    response = await client.post(
        "/api/v1/identity/verify",
        json={"identity_verification_id": "someone-elses"},
        headers=_auth(1),
    )
    assert response.status_code == 400


async def test_transport_failure_is_502_not_a_silent_pass(client, db, stub):
    await _seed(db)
    stub.error = PortOneTransportError("timeout")
    response = await client.post(
        "/api/v1/identity/verify",
        json={"identity_verification_id": "iv_1"},
        headers=_auth(1),
    )
    assert response.status_code == 502
    assert await db.scalar(select(MemberIdentity)) is None


async def test_same_verification_cannot_be_claimed_by_two_members(client, db, stub):
    """남의 인증 id 를 주워 자기 계정에 붙이는 길을 막는다."""
    await _seed(db, 1)
    await _seed(db, 2)
    first = await client.post(
        "/api/v1/identity/verify",
        json={"identity_verification_id": "iv_1"},
        headers=_auth(1),
    )
    assert first.status_code == 200

    second = await client.post(
        "/api/v1/identity/verify",
        json={"identity_verification_id": "iv_1"},
        headers=_auth(2),
    )
    assert second.status_code == 409


async def test_reverifying_overwrites_the_same_row(client, db, stub):
    """번호를 바꿔 다시 인증하면 행이 늘지 않고 갱신된다."""
    await _seed(db)
    await client.post(
        "/api/v1/identity/verify",
        json={"identity_verification_id": "iv_1"},
        headers=_auth(1),
    )
    stub.payload = _verified_payload(iv_id="iv_2", birth="1990-12-31")
    await client.post(
        "/api/v1/identity/verify",
        json={"identity_verification_id": "iv_2"},
        headers=_auth(1),
    )

    rows = list(await db.scalars(select(MemberIdentity)))
    assert len(rows) == 1
    assert rows[0].identity_verification_id == "iv_2"
    assert rows[0].birth_date == date(1990, 12, 31)


async def test_name_and_phone_number_are_not_stored(client, db, stub):
    """우리 서비스가 다시 쓸 곳이 없는 개인정보는 받아도 남기지 않는다."""
    await _seed(db)
    await client.post(
        "/api/v1/identity/verify",
        json={"identity_verification_id": "iv_1"},
        headers=_auth(1),
    )
    row = await db.scalar(select(MemberIdentity))
    stored = {c.name for c in row.__table__.columns}
    assert "name" not in stored
    assert "phone_number" not in stored


# ── 조회 ──────────────────────────────────────────────────────────


async def test_me_returns_false_before_verifying(client, db, stub):
    """인증하지 않은 회원도 200 을 받는다 — `verified: false` 가 답이다."""
    await _seed(db)
    response = await client.get("/api/v1/identity/me", headers=_auth(1))
    assert response.status_code == 200
    assert response.json()["verified"] is False
    assert response.json()["is_adult"] is False


async def test_me_reflects_a_completed_verification(client, db, stub):
    await _seed(db)
    await client.post(
        "/api/v1/identity/verify",
        json={"identity_verification_id": "iv_1"},
        headers=_auth(1),
    )
    response = await client.get("/api/v1/identity/me", headers=_auth(1))
    assert response.json()["verified"] is True
    assert response.json()["is_adult"] is True


# ── 성인 판정 ─────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "birth,today,expected",
    [
        # 연 나이 기준(청소년보호법): 2026 - 2007 = 19 → 생일 전이라도 성인이다.
        (date(2007, 12, 31), date(2026, 1, 1), True),
        (date(2008, 1, 1), date(2026, 12, 31), False),
        (date(1990, 6, 15), date(2026, 9, 9), True),
    ],
)
def test_adult_uses_year_age_not_birthday(birth, today, expected):
    """만 나이로 계산하면 같은 해에 태어난 사람이 생일 전후로 갈려 등급 기준과 어긋난다."""
    row = MemberIdentity(member_id=1, identity_verification_id="iv", birth_date=birth)
    assert is_adult(row, today=today) is expected


def test_unknown_birth_date_is_not_adult():
    """모를 때 성인으로 두면 미성년자를 통과시킨다 — 손해가 한쪽으로만 크다."""
    assert is_adult(None) is False
    assert is_adult(MemberIdentity(member_id=1, identity_verification_id="iv")) is False



# ── 사전신청 보너스 ────────────────────────────────────────────────
# 사전신청 때 휴대폰 번호를 적고, 나중에 그 번호로 본인인증하면 보너스를 준다.
# 인증 응답의 번호는 `_verified_payload` 의 01012345678 이다.

from app.models.system.preregistration import Preregistration  # noqa: E402
from app.services.credit import get_balance  # noqa: E402


async def _preregister(client, contact):
    r = await client.post(
        "/api/v1/preregistrations", json={"contact": contact, "privacy_agreed": True}
    )
    assert r.status_code == 201, r.text


async def _verify(client, mid, iv_id="iv_1"):
    r = await client.post(
        "/api/v1/identity/verify", json={"identity_verification_id": iv_id}, headers=_auth(mid)
    )
    assert r.status_code == 200, r.text
    return r.json()


async def test_verifying_the_registered_number_pays_the_bonus(client, db, stub):
    db.add(Member(id=7, status="active"))
    await db.flush()
    await _preregister(client, "010-1234-5678")

    body = await _verify(client, 7)

    assert body["preregister_bonus_credits"] == 30
    assert await get_balance(db, 7) == (30, 0, 30)
    row = await db.scalar(select(Preregistration))
    assert row.bonus_member_id == 7
    assert row.member_id == 7


async def test_a_different_number_pays_nothing(client, db, stub):
    db.add(Member(id=7, status="active"))
    await db.flush()
    await _preregister(client, "010-9999-0000")

    body = await _verify(client, 7)

    assert body["preregister_bonus_credits"] == 0
    assert await get_balance(db, 7) == (0, 0, 0)


async def test_the_number_pays_out_once_even_across_accounts(client, db, stub):
    db.add(Member(id=7, status="active"))
    db.add(Member(id=8, status="active"))
    await db.flush()
    await _preregister(client, "01012345678")
    await _preregister(client, "+82 10-1234-5678")

    first = await _verify(client, 7, "iv_1")
    again = await _verify(client, 7, "iv_1")
    stub.payload = {**_verified_payload(iv_id="iv_2")}
    other = await _verify(client, 8, "iv_2")

    assert first["preregister_bonus_credits"] == 30
    assert again["preregister_bonus_credits"] == 0
    assert other["preregister_bonus_credits"] == 0
    assert await get_balance(db, 7) == (30, 0, 30)
    assert await get_balance(db, 8) == (0, 0, 0)


async def test_email_registration_never_pays(client, db, stub):
    db.add(Member(id=7, status="active"))
    await db.flush()
    await _preregister(client, "mail@example.com")

    body = await _verify(client, 7)

    assert body["preregister_bonus_credits"] == 0


async def test_verification_works_when_the_bonus_is_switched_off(client, db, stub):
    from tests.app_settings_seed import set_app_setting

    db.add(Member(id=7, status="active"))
    await db.flush()
    await _preregister(client, "010-1234-5678")
    await set_app_setting(db, "promo.preregister.bonus_credits", "0")

    body = await _verify(client, 7)

    assert body["verified"] is True
    assert body["preregister_bonus_credits"] == 0
    assert await get_balance(db, 7) == (0, 0, 0)


@pytest.mark.parametrize(
    ("key", "bad"),
    [
        ("promo.preregister.bonus_credits", None),
        ("promo.preregister.bonus_credits", "many"),
        ("credit.bonus_expire_days", None),
        ("credit.bonus_expire_days", "-1"),
    ],
)
async def test_verification_succeeds_when_a_bonus_setting_is_unavailable(
    client, db, stub, key, bad
):
    """보너스 설정을 못 읽어도 본인인증은 성공하고 저장된다. 보너스만 주지 않는다."""
    from tests.app_settings_seed import delete_app_setting, set_app_setting

    db.add(Member(id=7, status="active"))
    await db.flush()
    # 신청 화면(F12)도 같은 설정을 읽으므로 신청을 먼저 받고 행을 깬다.
    await _preregister(client, "010-1234-5678")
    if bad is None:
        await delete_app_setting(db, key)
    else:
        await set_app_setting(db, key, bad)

    body = await _verify(client, 7)

    assert body["verified"] is True
    assert body["preregister_bonus_credits"] == 0
    assert await get_balance(db, 7) == (0, 0, 0)
    identity = await db.scalar(select(MemberIdentity).where(MemberIdentity.member_id == 7))
    assert identity is not None and identity.verified_at is not None
    row = await db.scalar(select(Preregistration))
    assert row.bonus_member_id is None
    assert row.bonus_granted_at is None
