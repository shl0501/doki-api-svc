"""오퍼월(무료 충전소) 포스트백과 띄울 공급자 목록(2026-11-06, `services.credit.offerwall`).

보려는 것: 맞는 포스트백은 한 번 지급, 같은 거래는 다시 지급하지 않음, 서명 틀림 403, 꺼진·모르는
공급자 404, 허용 IP, 보상 범위, 모르는 회원·게스트, 시크릿 없음 503, POST 폼·JSON, 공급자 목록.
"""

import hashlib
import hmac
import json

import pytest
from sqlalchemy import func, select

from app.models.credit.credit_history import CreditHistory
from app.models.credit.credit_lot import CreditLot
from app.models.credit.offerwall_reward import OfferwallReward
from app.models.credit.unprocessed_callback import UnprocessedCallback
from app.models.member.member import Member
from app.services.auth import create_access_token
from app.services.credit import get_balance, offerwall
from tests.app_settings_seed import set_app_setting

SECRET = "test-offerwall-secret"
PATH = "/api/v1/offerwall/pincrux/postback"
PROVIDERS_PATH = "/api/v1/offerwall/providers"


def _config(**overrides) -> dict:
    config = {
        "enabled": True,
        "title": "무료 충전소",
        "launch_url": "https://offerwall.example.com/start?uid={user_key}&app=doki",
        "user_param": "user_id",
        "txn_param": "transaction_id",
        "reward_param": "reward",
        "sign_param": "sign",
        "sign_fields": ["user_id", "transaction_id", "reward"],
        "sign_algo": "md5",
        "allowed_ips": [],
        "max_reward": 1000,
        "ok_body": "OK",
        "dup_body": "DUP",
    }
    config.update(overrides)
    return config


async def _enable(db, monkeypatch, **overrides) -> None:
    monkeypatch.setenv("OFFERWALL_SECRET_PINCRUX", SECRET)
    from app.config import get_settings

    get_settings.cache_clear()
    await set_app_setting(db, "offerwall.providers", json.dumps({"pincrux": _config(**overrides)}))
    await db.commit()


async def _member(db, member_id: int = 7, *, status: str = "active") -> None:
    db.add(Member(id=member_id, status=status))
    await db.commit()


def _signed(user_id="7", txn="tx-1", reward="100", *, algo="md5", secret=SECRET) -> dict:
    message = f"{user_id}{txn}{reward}"
    if algo == "hmac-sha256":
        sign = hmac.new(secret.encode(), message.encode(), hashlib.sha256).hexdigest()
    else:
        sign = hashlib.new(algo, (message + secret).encode()).hexdigest()
    return {"user_id": user_id, "transaction_id": txn, "reward": reward, "sign": sign}


@pytest.fixture(autouse=True)
def _clear_settings_cache():
    from app.config import get_settings

    yield
    get_settings.cache_clear()


async def test_valid_postback_grants_once(client, db, monkeypatch):
    await _member(db)
    await _enable(db, monkeypatch)

    response = await client.get(PATH, params=_signed())
    assert response.status_code == 200
    assert response.text == "OK"

    row = await db.scalar(select(OfferwallReward))
    assert (row.provider, row.transaction_id, row.member_id, row.credits) == (
        "pincrux",
        "tx-1",
        7,
        100,
    )
    history = await db.scalar(select(CreditHistory).where(CreditHistory.party_id == 7))
    assert history.reference_type == "offerwall"
    assert history.reference_id == row.id
    assert history.transaction_type == "보너스"
    assert (history.free_amount, history.paid_amount) == (100, 0)
    assert history.idempotency_key == "offerwall:pincrux:tx-1"
    lot = await db.scalar(select(CreditLot))
    assert lot.expires_at is None
    assert (await get_balance(db, 7))[0] == 100


async def test_duplicate_postback_does_not_grant_again(client, db, monkeypatch):
    await _member(db)
    await _enable(db, monkeypatch)

    assert (await client.get(PATH, params=_signed())).text == "OK"
    again = await client.get(PATH, params=_signed())
    assert again.status_code == 200
    assert again.text == "DUP"
    # 같은 거래 id 로 보상을 바꿔 보내도 지급하지 않는다.
    changed = await client.get(PATH, params=_signed(reward="500"))
    assert changed.text == "DUP"

    assert await db.scalar(select(func.count()).select_from(OfferwallReward)) == 1
    assert await db.scalar(select(func.count()).select_from(CreditHistory)) == 1
    assert (await get_balance(db, 7))[0] == 100


async def test_bad_signature_is_403_and_leaves_nothing(client, db, monkeypatch):
    await _member(db)
    await _enable(db, monkeypatch)

    forged = _signed(secret="wrong-secret")
    response = await client.get(PATH, params=forged)
    assert response.status_code == 403
    assert response.json()["code"] == "OFFERWALL_SIGNATURE_INVALID"

    # 서명 없이 보상만 바꿔도 막힌다.
    tampered = {**_signed(), "reward": "999"}
    assert (await client.get(PATH, params=tampered)).status_code == 403
    unsigned = {k: v for k, v in _signed().items() if k != "sign"}
    assert (await client.get(PATH, params=unsigned)).status_code == 403

    assert await db.scalar(select(func.count()).select_from(OfferwallReward)) == 0
    assert await db.scalar(select(func.count()).select_from(UnprocessedCallback)) == 0


async def test_signature_is_case_insensitive_hex(client, db, monkeypatch):
    await _member(db)
    await _enable(db, monkeypatch, sign_algo="sha256")
    params = _signed(algo="sha256")
    params["sign"] = params["sign"].upper()
    response = await client.get(PATH, params=params)
    assert response.status_code == 200


async def test_hmac_signature_over_post_form(client, db, monkeypatch):
    await _member(db)
    await _enable(db, monkeypatch, sign_algo="hmac-sha256")
    response = await client.post(PATH, data=_signed(algo="hmac-sha256"))
    assert response.status_code == 200
    assert response.text == "OK"


async def test_post_json_body(client, db, monkeypatch):
    await _member(db)
    await _enable(db, monkeypatch)
    body = _signed()
    body["reward"] = 100  # 숫자로 와도 받은 값의 글자로 서명을 본다.
    response = await client.post(PATH, json=body)
    assert response.status_code == 200
    assert (await get_balance(db, 7))[0] == 100


async def test_default_config_is_off(client, db, monkeypatch):
    """마이그레이션 기본값 `{}` — 어떤 공급자도 받지 않는다."""
    await _member(db)
    monkeypatch.setenv("OFFERWALL_SECRET_PINCRUX", SECRET)
    response = await client.get(PATH, params=_signed())
    assert response.status_code == 404
    assert response.json()["code"] == "OFFERWALL_PROVIDER_NOT_FOUND"


async def test_disabled_or_unknown_provider_is_404(client, db, monkeypatch):
    await _member(db)
    await _enable(db, monkeypatch, enabled=False)
    assert (await client.get(PATH, params=_signed())).status_code == 404
    other = await client.get("/api/v1/offerwall/tnk/postback", params=_signed())
    assert other.status_code == 404
    assert await db.scalar(select(func.count()).select_from(OfferwallReward)) == 0


async def test_missing_secret_is_503(client, db, monkeypatch):
    await _member(db)
    await _enable(db, monkeypatch)
    monkeypatch.delenv("OFFERWALL_SECRET_PINCRUX")
    from app.config import get_settings

    get_settings.cache_clear()
    response = await client.get(PATH, params=_signed())
    assert response.status_code == 503
    assert response.json()["code"] == "OFFERWALL_NOT_CONFIGURED"


async def test_ip_allowlist(client, db, monkeypatch):
    await _member(db)
    # 테스트 클라이언트의 주소는 127.0.0.1 이다.
    await _enable(db, monkeypatch, allowed_ips=["203.0.113.0/24"])
    blocked = await client.get(PATH, params=_signed())
    assert blocked.status_code == 403
    assert blocked.json()["code"] == "OFFERWALL_IP_NOT_ALLOWED"
    # 믿지 않는 X-Forwarded-For 로 우회하지 못한다 — 주소는 uvicorn 이 정한다.
    spoofed = await client.get(
        PATH, params=_signed(), headers={"X-Forwarded-For": "203.0.113.5"}
    )
    assert spoofed.status_code == 403

    await set_app_setting(
        db, "offerwall.providers", json.dumps({"pincrux": _config(allowed_ips=["127.0.0.1"])})
    )
    await db.commit()
    assert (await client.get(PATH, params=_signed())).status_code == 200


@pytest.mark.parametrize("reward", ["0", "-5", "1001", "abc"])
async def test_reward_out_of_range_is_400(client, db, monkeypatch, reward):
    await _member(db)
    await _enable(db, monkeypatch)
    response = await client.get(PATH, params=_signed(reward=reward))
    assert response.status_code == 400
    assert response.json()["code"] == "OFFERWALL_REWARD_OUT_OF_RANGE"
    assert await db.scalar(select(func.count()).select_from(CreditHistory)) == 0
    recorded = await db.scalar(select(UnprocessedCallback))
    assert (recorded.source, recorded.external_id, recorded.error_code) == (
        "offerwall",
        "pincrux:tx-1",
        "OFFERWALL_REWARD_OUT_OF_RANGE",
    )


async def test_max_reward_is_inclusive(client, db, monkeypatch):
    await _member(db)
    await _enable(db, monkeypatch)
    assert (await client.get(PATH, params=_signed(reward="1000"))).status_code == 200


@pytest.mark.parametrize(("reward", "credits"), [("3.5", 3), ("0.35", 1), ("7.0", 7)])
async def test_fractional_reward_rounds_down_to_at_least_one(client, db, monkeypatch, reward, credits):
    # TNK 전환비율이 소수(3.5)라 포인트도 소수로 올 수 있다. 거절하면 유저가 아무것도 못 받는다.
    await _member(db)
    await _enable(db, monkeypatch)
    assert (await client.get(PATH, params=_signed(reward=reward))).status_code == 200
    assert (await db.scalar(select(OfferwallReward))).credits == credits


@pytest.mark.parametrize("user_id", ["999", "abc", "0"])
async def test_unknown_user_is_400(client, db, monkeypatch, user_id):
    await _member(db)
    await _enable(db, monkeypatch)
    response = await client.get(PATH, params=_signed(user_id=user_id))
    assert response.status_code == 400
    assert response.json()["code"] == "OFFERWALL_USER_UNKNOWN"
    assert await db.scalar(select(func.count()).select_from(OfferwallReward)) == 0
    assert await db.scalar(select(func.count()).select_from(UnprocessedCallback)) == 1


async def test_guest_member_is_not_rewarded(client, db, monkeypatch):
    await _member(db, status="guest")
    await _enable(db, monkeypatch)
    response = await client.get(PATH, params=_signed())
    assert response.status_code == 400
    assert response.json()["code"] == "OFFERWALL_USER_UNKNOWN"


async def test_missing_transaction_id_is_400(client, db, monkeypatch):
    await _member(db)
    await _enable(db, monkeypatch)
    response = await client.get(PATH, params=_signed(txn=""))
    assert response.status_code == 400
    assert response.json()["code"] == "OFFERWALL_BAD_POSTBACK"


# ── 설정 검사 ──────────────────────────────────────────────────


@pytest.mark.parametrize(
    "item",
    [
        {"enabled": True, "sign_algo": "md5"},  # max_reward 없음
        {"enabled": True, "max_reward": 100},  # sign_algo 없음
        {"enabled": True, "sign_algo": "sha1", "max_reward": 100},
        {"enable": True, "sign_algo": "md5", "max_reward": 100},  # 오타
        {"sign_algo": "md5", "max_reward": 100, "allowed_ips": ["not-an-ip"]},
        {"sign_algo": "md5", "max_reward": 100, "launch_url": "http://plain.example.com"},
    ],
)
def test_invalid_provider_config_is_rejected(item):
    with pytest.raises(ValueError):
        offerwall.parse_providers(json.dumps({"pincrux": item}))


def test_invalid_provider_key_is_rejected():
    with pytest.raises(ValueError):
        offerwall.parse_providers(json.dumps({"Pin-Crux": _config()}))


# ── 띄울 공급자 목록 ────────────────────────────────────────────


def _auth(member_id: int = 7) -> dict[str, str]:
    return {"Authorization": f"Bearer {create_access_token(member_id)}"}


async def test_providers_empty_by_default(client, db):
    await _member(db)
    response = await client.get(PROVIDERS_PATH, headers=_auth())
    assert response.status_code == 200
    assert response.json() == []


async def test_providers_requires_login(client, db):
    assert (await client.get(PROVIDERS_PATH)).status_code == 401


async def test_providers_lists_enabled_with_member_url(client, db, monkeypatch):
    await _member(db)
    await _enable(db, monkeypatch)
    await set_app_setting(
        db,
        "offerwall.providers",
        json.dumps(
            {
                "pincrux": _config(),
                "tnk": _config(enabled=False),
                "adpopcorn": _config(launch_url=None),
            }
        ),
    )
    await db.commit()

    response = await client.get(PROVIDERS_PATH, headers=_auth())
    assert response.json() == [
        {
            "provider": "pincrux",
            "title": "무료 충전소",
            "url": "https://offerwall.example.com/start?uid=7&app=doki",
        }
    ]


async def test_providers_empty_for_guest(client, db, monkeypatch):
    await _member(db, status="guest")
    await _enable(db, monkeypatch)
    response = await client.get(PROVIDERS_PATH, headers=_auth())
    assert response.status_code == 200
    assert response.json() == []


async def test_test_member_ids_open_only_for_testers(client, db, monkeypatch):
    """dev 가 실서버라 처음엔 테스터에게만 연다 — 목록도 지급도 그 회원만."""
    await _member(db)
    await _member(db, 8)
    await _enable(db, monkeypatch, test_member_ids=[7])

    tester = await client.get(PROVIDERS_PATH, headers=_auth(7))
    assert [p["provider"] for p in tester.json()] == ["pincrux"]
    other = await client.get(PROVIDERS_PATH, headers=_auth(8))
    assert other.json() == []

    assert (await client.get(PATH, params=_signed())).text == "OK"
    outsider = await client.get(PATH, params=_signed(user_id="8", txn="tx-2"))
    assert outsider.status_code == 400
    assert outsider.json()["code"] == "OFFERWALL_USER_UNKNOWN"
    assert (await get_balance(db, 8))[0] == 0


def test_test_member_ids_must_be_member_ids():
    for bad in ("7", [0], ["7"], [True]):
        with pytest.raises(ValueError):
            offerwall.parse_providers(json.dumps({"pincrux": _config(test_member_ids=bad)}))


async def test_tnk_style_prefix_secret_post_form(client, db, monkeypatch):
    """TNK 콜백: POST 폼, md_chk = MD5(app_key + md_user_nm + seq_id), 시크릿이 앞."""
    await _member(db)
    monkeypatch.setenv("OFFERWALL_SECRET_TNK", SECRET)
    from app.config import get_settings

    get_settings.cache_clear()
    tnk = _config(
        user_param="md_user_nm", txn_param="seq_id", reward_param="pay_pnt", sign_param="md_chk",
        sign_fields=["md_user_nm", "seq_id"], sign_algo="md5", secret_position="prefix",
    )
    await set_app_setting(db, "offerwall.providers", json.dumps({"tnk": tnk}))
    await db.commit()

    md_chk = hashlib.md5((SECRET + "7" + "seq-123").encode()).hexdigest()
    form = {"seq_id": "seq-123", "pay_pnt": "70", "md_user_nm": "7", "md_chk": md_chk,
            "app_id": "1", "pay_dt": "1577343412017", "app_nm": "광고", "pay_amt": "100.0", "actn_id": "0"}
    response = await client.post("/api/v1/offerwall/tnk/postback", data=form)
    assert response.status_code == 200
    assert (await get_balance(db, 7))[0] == 70

    # 시크릿을 뒤에 붙인 서명은 거절한다.
    wrong = hashlib.md5(("7" + "seq-124" + SECRET).encode()).hexdigest()
    bad = await client.post("/api/v1/offerwall/tnk/postback", data={**form, "seq_id": "seq-124", "md_chk": wrong})
    assert bad.status_code == 403


async def test_console_test_user_gets_ok_without_grant(client, db, monkeypatch):
    """TNK 콘솔 '포인트지급 테스트'는 md_user_nm=TNK_TEST… 를 보낸다 — 성공으로 답하고 아무것도 지급하지 않는다."""
    await _member(db)
    await _enable(db, monkeypatch, test_user_prefix="TNK_TEST")
    response = await client.get(PATH, params=_signed(user_id="TNK_TEST123456789", txn="801152860"))
    assert response.status_code == 200 and response.text == "OK"
    assert await db.scalar(select(func.count()).select_from(OfferwallReward)) == 0
    assert await db.scalar(select(func.count()).select_from(CreditHistory)) == 0
    # 서명이 틀리면 테스트 값이어도 막는다.
    forged = _signed(user_id="TNK_TEST1", secret="wrong")
    assert (await client.get(PATH, params=forged)).status_code == 403
