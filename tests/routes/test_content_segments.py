"""회원 무리별 콘텐츠 노출(`content.segments`) — 캐릭터 목록·탐색·쇼츠 피드."""

import json
from datetime import datetime, timezone

import pytest

from app.models.character.character import Character
from app.models.media.media import Media
from app.models.member.member import Member
from app.models.shorts.shorts import Shorts
from app.services.auth import create_access_token
from app.services.content_segments import Segments, hidden_for_viewer, parse_segments
from tests.app_settings_seed import set_app_setting

SINCE = "2026-11-10T00:00:00+09:00"
OLD = datetime(2026, 11, 1, tzinfo=timezone.utc)
NEW = datetime(2026, 11, 12, tzinfo=timezone.utc)


def _auth(mid):
    return {"Authorization": f"Bearer {create_access_token(mid)}"}


async def _seed(db):
    db.add(Member(id=1, status="active", created_at=OLD))  # 기존 회원
    db.add(Member(id=2, status="active", created_at=NEW))  # 신규 회원
    db.add(Member(id=3, status="active", created_at=OLD))  # 미리보기(관리자)
    for cid, name in ((1, "Everyone"), (2, "PreviewOnly"), (3, "NewOnly"), (4, "ExistingOnly")):
        db.add(Character(id=cid, is_active=True, name=name, handle=name.lower()))
        db.add(Media(id=cid, media_type="video"))
        db.add(Shorts(id=100 + cid, character_id=cid, media_id=cid, caption=name))
    db.add(Media(id=9, media_type="video"))
    db.add(Shorts(id=109, character_id=1, media_id=9, caption="preview-short"))
    await db.flush()
    await set_app_setting(db, "content.segments", json.dumps({
        "preview_member_ids": [3],
        "new_member_since": SINCE,
        "characters": {"2": "preview", "3": "new", "4": "existing"},
        "shorts": {"109": "preview"},
    }))


async def _names(client, headers):
    body = (await client.get("/api/v1/characters?limit=50", headers=headers)).json()
    return {c["name"] for c in body["characters"]}


async def _shorts(client, headers):
    body = (await client.get("/api/v1/shorts?limit=50", headers=headers)).json()
    return {s["id"] for s in body["shorts"]}


async def test_character_list_follows_member_segment(client, db):
    await _seed(db)

    assert await _names(client, _auth(1)) == {"Everyone", "ExistingOnly"}
    assert await _names(client, _auth(2)) == {"Everyone", "NewOnly"}
    assert await _names(client, _auth(3)) == {"Everyone", "PreviewOnly", "NewOnly", "ExistingOnly"}
    # 로그인 전은 아직 가입하지 않은 사람 — 신규로 본다.
    assert await _names(client, {}) == {"Everyone", "NewOnly"}


async def test_search_follows_member_segment(client, db):
    await _seed(db)

    body = (await client.get("/api/v1/characters/search?q=only", headers=_auth(1))).json()

    assert {c["name"] for c in body["characters"]} == {"ExistingOnly"}


async def test_shorts_feed_follows_member_segment(client, db):
    await _seed(db)

    assert await _shorts(client, _auth(1)) == {101, 104}
    assert await _shorts(client, _auth(2)) == {101, 103}
    assert await _shorts(client, _auth(3)) == {101, 102, 103, 104, 109}


async def test_empty_segments_change_nothing(client, db):
    await _seed(db)
    await set_app_setting(db, "content.segments", "{}")

    assert await _names(client, _auth(1)) == {"Everyone", "PreviewOnly", "NewOnly", "ExistingOnly"}
    assert await _shorts(client, _auth(2)) == {101, 102, 103, 104, 109}


async def test_detail_is_not_blocked(client, db):
    """노출만 가른다 — 상세 조회는 `character.hidden_ids` 처럼 막지 않는다."""
    await _seed(db)

    r = await client.get("/api/v1/characters/2", headers=_auth(1))

    assert r.status_code == 200


def test_listed_member_is_new_regardless_of_join_date():
    segments = Segments(new_member_ids=frozenset({1}), characters={3: "new", 4: "existing"})

    hidden = hidden_for_viewer(segments, member_id=1, joined_at=OLD)

    assert hidden.character_ids == frozenset({4})


async def test_new_member_ids_hide_existing_only_content(client, db):
    await _seed(db)
    await set_app_setting(db, "content.segments", json.dumps({
        "new_member_ids": [1],
        "new_member_since": SINCE,
        "characters": {"4": "existing"},
    }))

    assert "ExistingOnly" not in await _names(client, _auth(1))


def test_without_cutoff_nobody_is_new():
    segments = Segments(characters={3: "new", 4: "existing"})

    hidden = hidden_for_viewer(segments, member_id=1, joined_at=NEW)

    assert hidden.character_ids == frozenset({3})


async def test_pilot_members_see_pilot_content_only(client, db):
    """파일럿 회원은 `pilot` 만 더 본다 — 테스터(`preview`) 콘텐츠는 여전히 못 본다."""
    await _seed(db)
    db.add(Member(id=4, status="active", created_at=OLD))  # 파일럿
    db.add(Character(id=5, is_active=True, name="PilotOnly", handle="pilotonly"))
    db.add(Media(id=5, media_type="video"))
    db.add(Shorts(id=105, character_id=5, media_id=5, caption="PilotOnly"))
    await db.flush()
    await set_app_setting(db, "content.segments", json.dumps({
        "preview_member_ids": [3],
        "pilot_member_ids": [4],
        "new_member_since": SINCE,
        "characters": {"2": "preview", "3": "new", "4": "existing", "5": "pilot"},
        "shorts": {"109": "preview"},
    }))

    assert await _names(client, _auth(4)) == {"Everyone", "ExistingOnly", "PilotOnly"}
    assert await _shorts(client, _auth(4)) == {101, 104, 105}
    assert "PilotOnly" not in await _names(client, _auth(1))
    assert "PilotOnly" not in await _names(client, _auth(2))
    assert "PilotOnly" not in await _names(client, {})
    assert "PilotOnly" in await _names(client, _auth(3))


def test_pilot_member_keeps_new_member_split():
    segments = Segments(
        pilot_member_ids=frozenset({2}),
        new_member_since=datetime.fromisoformat(SINCE),
        characters={3: "new", 4: "existing", 5: "pilot", 6: "preview"},
    )

    hidden = hidden_for_viewer(segments, member_id=2, joined_at=NEW)

    assert hidden.character_ids == frozenset({4, 6})


@pytest.mark.parametrize("raw", [
    "[]",
    '{"charcters": {"1": "new"}}',
    '{"characters": {"1": "everyone"}}',
    '{"characters": {"0": "new"}}',
    '{"preview_member_ids": ["3"]}',
    '{"pilot_member_ids": [0]}',
    '{"new_member_ids": [true]}',
    '{"new_member_since": "2026-11-10T00:00:00"}',
])
def test_rejects_bad_values(raw):
    with pytest.raises(ValueError):
        parse_segments(raw)
