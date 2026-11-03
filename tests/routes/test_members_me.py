from datetime import date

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
    db.add(UserCredit(id=1, party_id=1, paid_credit=2400, free_credit=0, total_credit=2400))
    db.add(Character(id=1))
    db.add(CharacterFollow(id=1, member_id=1, character_id=1))
    await db.flush()

    r = await client.get("/api/v1/members/me", headers=_auth(1))
    assert r.status_code == 200
    body = r.json()
    assert body["email"] == "u@ex.com"
    assert body["credit_balance"] == 2400
    assert body["following_count"] == 1
    assert body["preferred_locale"] is None


async def test_member_can_update_preferred_locale(client, db):
    await _make_member(db, 1)

    response = await client.patch(
        "/api/v1/members/me/preferences",
        headers=_auth(1),
        json={"preferred_locale": "en-US"},
    )

    assert response.status_code == 200
    assert response.json() == {"preferred_locale": "en-US"}
    me = await client.get("/api/v1/members/me", headers=_auth(1))
    assert me.json()["preferred_locale"] == "en-US"

    japanese = await client.patch(
        "/api/v1/members/me/preferences",
        headers=_auth(1),
        json={"preferred_locale": "ja-JP"},
    )
    assert japanese.status_code == 200
    assert japanese.json() == {"preferred_locale": "ja-JP"}


async def test_member_locale_rejects_unsupported_value(client, db):
    await _make_member(db, 1)
    response = await client.patch(
        "/api/v1/members/me/preferences",
        headers=_auth(1),
        json={"preferred_locale": "fr-FR"},
    )
    assert response.status_code == 422


async def test_profile_rejects_member_younger_than_16(client, db):
    await _make_member(db, 1)
    today = date.today()
    too_young = today.replace(year=today.year - 15)

    response = await client.patch(
        "/api/v1/members/me",
        headers=_auth(1),
        json={"nickname": "테스트", "birth_date": too_young.isoformat(), "gender": "none"},
    )

    assert response.status_code == 400
    assert response.json()["detail"] == "만 16세 이상만 이용할 수 있습니다."


async def test_profile_accepts_member_on_16th_birthday(client, db):
    await _make_member(db, 1)
    today = date.today()
    birthday = today.replace(year=today.year - 16)

    response = await client.patch(
        "/api/v1/members/me",
        headers=_auth(1),
        json={"nickname": "테스트", "birth_date": birthday.isoformat(), "gender": "none"},
    )

    assert response.status_code == 200


def _profile_body(nickname):
    birth = date.today().replace(year=date.today().year - 20)
    return {"nickname": nickname, "birth_date": birth.isoformat(), "gender": "none"}


@pytest.mark.parametrize(
    "nickname",
    [
        "   ",            # 공백만
        "\t\n",          # 제어 문자만
        "\u200d",         # 결합자(ZWJ) 혼자
        "\u200b",         # 제로폭 공백
        "\u200b\u200c\u200d\ufeff",
        "가\u200b나",      # 사이에 섞인 서식 문자
        "\u3164",         # 한글 채움 문자(투명 닉네임)
        "\u3164\u3164",
        "\u2800",         # 점자 빈칸
        "\u0301",         # 결합 부호 혼자
        "\u3000",         # 전각 공백
    ],
)
async def test_profile_rejects_blank_or_invisible_nickname(client, db, nickname):
    await _make_member(db, 1)

    response = await client.patch("/api/v1/members/me", headers=_auth(1), json=_profile_body(nickname))

    assert response.status_code == 422
    me = await client.get("/api/v1/members/me", headers=_auth(1))
    assert me.json()["nickname"] is None


async def test_profile_strips_and_stores_nickname(client, db):
    await _make_member(db, 1)

    response = await client.patch("/api/v1/members/me", headers=_auth(1), json=_profile_body("  도키  "))

    assert response.status_code == 200
    assert response.json()["nickname"] == "도키"


async def test_profile_length_limit_applies_after_strip(client, db):
    await _make_member(db, 1)

    padded = await client.patch("/api/v1/members/me", headers=_auth(1), json=_profile_body("  " + "가" * 20 + "  "))
    too_long = await client.patch("/api/v1/members/me", headers=_auth(1), json=_profile_body("가" * 21))

    assert padded.status_code == 200
    assert padded.json()["nickname"] == "가" * 20
    assert too_long.status_code == 422


async def test_profile_accepts_nickname_with_inner_space_and_emoji(client, db):
    await _make_member(db, 1)

    response = await client.patch("/api/v1/members/me", headers=_auth(1), json=_profile_body("도키 랩 😀"))

    assert response.status_code == 200
    assert response.json()["nickname"] == "도키 랩 😀"


async def test_profile_accepts_zwj_emoji_sequence(client, db):
    await _make_member(db, 1)
    # 👩‍💻 — 이모지 조합은 결합자(U+200D)로 이어진다. 결합자만 따로 막지 않는다.
    technologist = "\U0001f469\u200d\U0001f4bb"

    response = await client.patch("/api/v1/members/me", headers=_auth(1), json=_profile_body("도키" + technologist))

    assert response.status_code == 200
    assert response.json()["nickname"] == "도키" + technologist


async def test_me_requires_auth(client, db):
    r = await client.get("/api/v1/members/me")
    assert r.status_code == 401


async def test_me_zero_credit_when_no_row(client, db):
    await _make_member(db, 1)
    r = await client.get("/api/v1/members/me", headers=_auth(1))
    assert r.json()["credit_balance"] == 0


async def test_me_401_when_member_missing(client, db):
    # member 행을 만들지 않고 토큰만 발급 — 탈퇴·삭제된 회원의 토큰과 같은 상태. 인증 단계에서 끊는다.
    r = await client.get("/api/v1/members/me", headers=_auth(12345))
    assert r.status_code == 401


async def test_hindi_ui_preference_selects_hindi_content_language(client, db):
    await _make_member(db, 1, preferred_locale="en-US")
    response = await client.patch(
        "/api/v1/members/me/preferences", headers=_auth(1),
        json={"preferred_locale": "hi-IN"},
    )
    assert response.status_code == 200
    assert response.json() == {"preferred_locale": "hi-IN"}
    me = await client.get("/api/v1/members/me", headers=_auth(1))
    assert me.json()["preferred_locale"] == "hi-IN"
    assert me.json()["content_locale"] == "hi"


async def test_spanish_ui_preference_selects_spanish_content_language(client, db):
    await _make_member(db, 1, preferred_locale="en-US")
    response = await client.patch(
        "/api/v1/members/me/preferences", headers=_auth(1),
        json={"preferred_locale": "es-ES"},
    )
    assert response.status_code == 200
    assert response.json() == {"preferred_locale": "es-ES"}
    me = await client.get("/api/v1/members/me", headers=_auth(1))
    assert me.json()["preferred_locale"] == "es-ES"
    assert me.json()["content_locale"] == "es"


async def test_hong_kong_ui_preference_selects_cantonese_content_language(client, db):
    await _make_member(db, 1, preferred_locale="en-US")
    response = await client.patch(
        "/api/v1/members/me/preferences", headers=_auth(1),
        json={"preferred_locale": "zh-HK"},
    )
    assert response.status_code == 200
    assert response.json() == {"preferred_locale": "zh-HK"}
    me = await client.get("/api/v1/members/me", headers=_auth(1))
    assert me.json()["preferred_locale"] == "zh-HK"
    assert me.json()["content_locale"] == "yue"
