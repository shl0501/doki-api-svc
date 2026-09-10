import uuid
import pytest
from sqlalchemy import select, func
from app.models import Character, CharacterStage, CharacterClip, CharacterMedia, Media
from app.services.character import clip, media

async def setup_stage(db, number=1):
    character = Character(name="test")
    db.add(character)
    await db.flush()
    stage = CharacterStage(character_id=character.id,stage_no=number,mode="MISSION",entry_relationship_stage="STRANGER",turn_limit=10,display_name="Display",title="Title")
    db.add(stage)
    await db.flush()
    return character, stage

async def test_clip_registration_uses_stage_fk_and_preserves_generation(db):
    character, stage = await setup_stage(db)
    row = await clip.register_clip(db,character_id=character.id,stage=1,clip_key="idle",key="original",size=10,is_video=True,status="live")
    assert row.character_stage_id == stage.id
    again = await clip.register_clip(db,character_id=character.id,stage=1,clip_key="idle",key="updated",size=20,is_video=True,status="live")
    assert again.id == row.id
    assert await clip.resolve_stage(db,character.id,3) == 1
    with pytest.raises(ValueError,match="Unknown character stage"):
        await clip.register_clip(db,character_id=character.id,stage=2,clip_key="idle",key="missing",size=1,is_video=True)
    assert await db.scalar(select(func.count()).select_from(CharacterClip)) == 1

async def test_media_placement_uses_stage_and_profile_has_no_stage(db):
    character, stage = await setup_stage(db)
    placed = await media.create_media_link(db,character_id=character.id,usage_type="stage_photo",stage=1,key="photo",size=1,is_video=False)
    profile = await media.create_media_link(db,character_id=character.id,usage_type="profile_photo",key="profile",size=1,is_video=False)
    assert placed.character_stage_id == stage.id
    assert profile.character_stage_id is None
    assert stage.display_name == "Display" and stage.title == "Title"

async def test_character_delete_cleans_stage_dependents(db):
    character, stage = await setup_stage(db)
    await clip.register_clip(db,character_id=character.id,stage=1,clip_key="idle",key="original",size=10,is_video=True)
    await media.create_media_link(db,character_id=character.id,usage_type="stage_photo",stage=1,key="photo",size=1,is_video=False)
    await db.delete(character)
    await db.flush()
    assert await db.scalar(select(func.count()).select_from(CharacterStage)) == 0
    assert await db.scalar(select(func.count()).select_from(CharacterClip)) == 0
    assert await db.scalar(select(func.count()).select_from(CharacterMedia)) == 0
