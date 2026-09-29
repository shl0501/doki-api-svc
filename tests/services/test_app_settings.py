"""DB 운영 설정 읽기.

값의 출처는 DB 하나다. 행이 없을 때 코드가 값을 지어내면 안 되고, 담아 둔 값은 정해진
시간 뒤에 다시 읽혀야 한다.
"""

import pytest

from app.services import app_settings
from tests.app_settings_seed import TEST_VALUES, delete_app_setting, set_app_setting


def test_every_declared_setting_has_a_seed_row():
    assert {setting.key for setting in app_settings.ALL_SETTINGS} == set(TEST_VALUES)


@pytest.mark.asyncio
async def test_get_returns_the_typed_value(db):
    assert await app_settings.get(db, app_settings.GUEST_CALL_LIMIT) == 3
    assert await app_settings.get(db, app_settings.HIDDEN_CHARACTER_IDS) == frozenset()


@pytest.mark.asyncio
async def test_missing_row_fails_instead_of_inventing_a_value(db):
    await delete_app_setting(db, "stage.min_clips")

    with pytest.raises(app_settings.AppSettingMissing):
        await app_settings.get(db, app_settings.STAGE_MIN_CLIPS)
    with pytest.raises(app_settings.AppSettingMissing):
        await app_settings.read_in_transaction(db, app_settings.STAGE_MIN_CLIPS)


@pytest.mark.parametrize(
    ("key", "setting", "value"),
    [
        ("guest.call_limit", app_settings.GUEST_CALL_LIMIT, "-1"),
        ("guest.call_limit", app_settings.GUEST_CALL_LIMIT, "three"),
        ("stage.min_clips", app_settings.STAGE_MIN_CLIPS, "0"),
        ("price.call_action_cost", app_settings.SPECIAL_CLIP_PRICE, "0"),
        ("payment.self_cancel_days", app_settings.PAYMENT_SELF_CANCEL_DAYS, "0"),
        ("character.hidden_ids", app_settings.HIDDEN_CHARACTER_IDS, "1,x"),
        ("character.hidden_ids", app_settings.HIDDEN_CHARACTER_IDS, "0"),
    ],
)
@pytest.mark.asyncio
async def test_out_of_range_value_is_rejected(db, key, setting, value):
    await set_app_setting(db, key, value)

    with pytest.raises(app_settings.AppSettingInvalid):
        await app_settings.get(db, setting)


@pytest.mark.asyncio
async def test_id_set_parses_a_comma_separated_list(db):
    await set_app_setting(db, "character.hidden_ids", " 1, 7 ,,12 ")

    assert await app_settings.get(db, app_settings.HIDDEN_CHARACTER_IDS) == frozenset(
        {1, 7, 12}
    )


@pytest.mark.asyncio
async def test_cached_value_is_reread_after_the_ttl(db, monkeypatch):
    from sqlalchemy import select

    from app.models.system.app_config import AppConfig

    clock = {"now": 1000.0}
    monkeypatch.setattr(app_settings.time, "monotonic", lambda: clock["now"])

    assert await app_settings.get(db, app_settings.GUEST_CALL_LIMIT) == 3

    # 운영자가 행을 고친다. 담아 둔 값을 버리지 않으므로 아직 옛 값이 보인다.
    row = await db.scalar(select(AppConfig).where(AppConfig.key == "guest.call_limit"))
    row.value = "5"
    await db.flush()

    clock["now"] += app_settings.CACHE_TTL_SECONDS - 1
    assert await app_settings.get(db, app_settings.GUEST_CALL_LIMIT) == 3

    clock["now"] += 1
    assert await app_settings.get(db, app_settings.GUEST_CALL_LIMIT) == 5


@pytest.mark.asyncio
async def test_transaction_read_ignores_the_cache(db):
    from sqlalchemy import select

    from app.models.system.app_config import AppConfig

    assert await app_settings.get(db, app_settings.CREDIT_BONUS_EXPIRE_DAYS) == 0

    row = await db.scalar(
        select(AppConfig).where(AppConfig.key == "credit.bonus_expire_days")
    )
    row.value = "30"
    await db.flush()

    assert (
        await app_settings.read_in_transaction(db, app_settings.CREDIT_BONUS_EXPIRE_DAYS)
        == 30
    )
