from app.models.character.character import Character
from app.models.media.file_store import FileStore
from app.models.media.media import Media
from app.models.character.character_video import CharacterVideo
from app.models.character.character_video_trigger import CharacterVideoTrigger


async def _add_call_video(db, character_id, play_type, *, emotion=None, key, triggers=None, mood_from=None):
    m = Media(media_type="video", status="ready")
    db.add(m)
    await db.flush()
    db.add(FileStore(media_id=m.id, variant_type="original", key=key, size_byte=1))
    cv = CharacterVideo(
        character_id=character_id,
        media_id=m.id,
        context="calls",
        play_type=play_type,
        emotion=emotion,
        mood_from=mood_from,
    )
    db.add(cv)
    await db.flush()
    for t in triggers or []:
        db.add(CharacterVideoTrigger(character_video_id=cv.id, value=t))
    await db.flush()


async def test_call_videos_grouped_by_type_and_mood(client, db):
    db.add(Character(id=1, voice_id=999, name="Minji"))
    await db.flush()
    await _add_call_video(db, 1, "idle", emotion="happy", key="api-svc/characters/1/calls/i1/original.mp4")
    await _add_call_video(db, 1, "idle", emotion="happy", key="api-svc/characters/1/calls/i2/original.mp4")
    await _add_call_video(db, 1, "idle", emotion="bad", key="api-svc/characters/1/calls/i3/original.mp4")
    await _add_call_video(db, 1, "idle", key="api-svc/characters/1/calls/i4/original.mp4")  # emotion None → neutral
    await _add_call_video(db, 1, "speaking", mood_from="neutral", emotion="happy", key="api-svc/characters/1/calls/s1/original.mp4")
    await _add_call_video(db, 1, "reaction", key="api-svc/characters/1/calls/r1/original.mp4", triggers=["칭찬", "좋아"])

    r = await client.get("/api/v1/characters/1/call-videos")
    assert r.status_code == 200
    body = r.json()
    assert body["character_id"] == 1
    # idle: 무드별 풀
    assert len(body["idle"]["happy"]) == 2
    assert len(body["idle"]["bad"]) == 1
    assert len(body["idle"]["neutral"]) == 1  # emotion None → neutral
    # speaking / reaction 목록
    assert len(body["speaking"]) == 1
    # speaking = mood_from(neutral) → emotion(happy) 전환
    assert body["speaking"][0]["mood_from"] == "neutral"
    assert body["speaking"][0]["emotion"] == "happy"
    assert len(body["reaction"]) == 1
    assert set(body["reaction"][0]["triggers"]) == {"칭찬", "좋아"}
    # URL 포함 확인
    assert "i1" in body["idle"]["happy"][0]["url"]


async def test_call_videos_excludes_videos_without_play_type(client, db):
    db.add(Character(id=1, voice_id=999, name="Minji"))
    await db.flush()
    # play_type 미지정(일반 카탈로그) → 통화 재생 대상 아님
    await _add_call_video(db, 1, None, key="api-svc/characters/1/calls/x/original.mp4")

    r = await client.get("/api/v1/characters/1/call-videos")
    assert r.status_code == 200
    body = r.json()
    assert body["idle"] == {}
    assert body["speaking"] == []
    assert body["reaction"] == []


async def test_call_videos_404_for_missing_character(client, db):
    r = await client.get("/api/v1/characters/999/call-videos")
    assert r.status_code == 404
