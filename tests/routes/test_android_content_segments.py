"""안드로이드에서만 신규·기존 분기를 해제하며 비공개 콘텐츠와 다른 플랫폼은 보존한다."""

import json

import pytest

from app.models.character.character import Character
from app.models.media.media import Media
from app.models.shorts.shorts import Shorts
from tests.app_settings_seed import delete_app_setting, set_app_setting
from tests.routes.test_content_segments import SINCE, _auth, _names, _seed, _shorts

KEY = "android.content_cohorts_enabled"


@pytest.mark.parametrize("member_id", [None, 1, 2])
@pytest.mark.parametrize("platform", ["android", "web", "ios"])
async def test_only_android_ignores_cohorts_but_preserves_preview_and_pilot(client, db, member_id, platform):
    await _seed(db)
    db.add(Character(id=5, is_active=True, name="PilotOnly", handle="pilotonly"))
    db.add(Media(id=5, media_type="video"))
    db.add(Shorts(id=105, character_id=5, media_id=5))
    await db.flush()
    await set_app_setting(db, "content.segments", json.dumps({
        "preview_member_ids": [3], "pilot_member_ids": [3], "new_member_since": SINCE,
        "characters": {"2": "preview", "3": "new", "4": "existing", "5": "pilot"},
        "shorts": {"109": "preview", "103": "existing", "101": "new"},
    }))
    await set_app_setting(db, KEY, "false")
    headers = {"X-Client-Platform": platform} | (_auth(member_id) if member_id else {})
    if platform == "android":
        assert await _names(client, headers) == {"Everyone", "NewOnly", "ExistingOnly"}
        assert await _shorts(client, headers) == {101, 103, 104}
    elif member_id == 1:
        assert await _names(client, headers) == {"Everyone", "ExistingOnly"}
        assert await _shorts(client, headers) == {104}
    else:
        assert await _names(client, headers) == {"Everyone", "NewOnly"}
        assert await _shorts(client, headers) == {101}


@pytest.mark.parametrize("value", [None, "broken", "true"])
async def test_missing_invalid_or_enabled_setting_preserves_android_cohorts(client, db, value):
    await _seed(db)
    if value is None:
        await delete_app_setting(db, KEY)
    else:
        await set_app_setting(db, KEY, value)
    headers = {"X-Client-Platform": "android"} | _auth(2)
    assert await _names(client, headers) == {"Everyone", "NewOnly"}
