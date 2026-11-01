"""테스터 먼저 보기: 꺼진 공개 스위치를 목록에 든 회원에게만 켜서 준다."""

from app.models.member.member import Member
from app.services.auth import create_access_token
from tests.app_settings_seed import set_app_setting


def _auth(mid):
    return {"Authorization": f"Bearer {create_access_token(mid)}"}


async def _config(client, headers=None):
    return (await client.get("/api/v1/app/config", headers=headers or {})).json()


async def test_testers_see_switch_on_others_off(client, db):
    db.add_all([Member(id=7, status="active"), Member(id=8, status="active")])
    await db.flush()
    await set_app_setting(db, "android.shorts_v2_member_ids", "7")
    await set_app_setting(db, "android.home_member_ids", "7,8")

    tester = await _config(client, _auth(7))
    assert tester["android.shorts_v2_enabled"] == "true"
    assert tester["android.home_enabled"] == "true"

    other = await _config(client, _auth(8))
    assert other["android.shorts_v2_enabled"] == "false"
    assert other["android.home_enabled"] == "true"

    anonymous = await _config(client)
    assert anonymous["android.shorts_v2_enabled"] == "false"
    assert anonymous["android.home_enabled"] == "false"
    # 테스터 목록 자체는 공개하지 않는다.
    assert "android.shorts_v2_member_ids" not in tester


async def test_switch_on_is_on_for_everyone(client, db):
    db.add(Member(id=8, status="active"))
    await db.flush()
    await set_app_setting(db, "android.shorts_v2_enabled", "true")
    assert (await _config(client, _auth(8)))["android.shorts_v2_enabled"] == "true"
    assert (await _config(client))["android.shorts_v2_enabled"] == "true"


async def test_broken_tester_list_does_not_break_config(client, db):
    db.add(Member(id=7, status="active"))
    await db.flush()
    await set_app_setting(db, "android.shorts_v2_member_ids", "seven")
    config = await _config(client, _auth(7))
    assert config["android.shorts_v2_enabled"] == "false"
