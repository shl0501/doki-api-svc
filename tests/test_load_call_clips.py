"""통화 영상 세트 적재 잡 — 등록·공개 시 옛 세트 내리기·되돌리기·목록 검증."""

import json

import pytest
from sqlalchemy import select
from sqlalchemy.orm import selectinload

from app.models.character.character import Character
from app.models.character.character_clip import CharacterClip
from app.models.character.character_stage import CharacterStage
from app.services.character.clip import call_clips, register_clip
from scripts.load_call_clips import apply_set, asset_key, load_manifest


def _set(status="draft", clips=None):
    return {
        "character_id": 5, "stage": 3, "generation": "e51", "status": status,
        "retire_other_generations": True,
        "clips": clips if clips is not None else [
            {"clip_key": "idle_good", "file": "x", "size_byte": 10, "play_type": "idle", "mood": "good",
             "mood_from": None, "triggers": [], "title": "기본 대기", "duration": 20},
            {"clip_key": "glad_good", "file": "x", "size_byte": 10, "play_type": "reaction", "mood": "good",
             "mood_from": "good", "emotion": "glad", "triggers": ["glad"], "title": "반가움", "duration": 10,
             "meta": {"source": "image-pipeline:emotion51", "motion_prompt": "..."},
             "use_when": "하은 3단계 — 오랜만에 연락이 와서 반가울 때"},
            {"clip_key": "sorry_bad", "file": "x", "size_byte": 10, "play_type": "reaction", "mood": "bad",
             "mood_from": "bad", "emotion": "sorry", "triggers": ["sorry"], "title": "미안함"},
        ],
    }


async def _seed(db):
    db.add(Character(id=5, name="이하은", handle="lee-haeun", is_active=True))
    db.add(CharacterStage(id=53, character_id=5, stage_no=3, mode="MISSION", entry_relationship_stage="FLIRTING", turn_limit=10))
    await db.flush()
    # 8월 세트(v1): 대기·반응·말하기·행동 버튼
    for key, play_type in (("idle_good", "idle"), ("giggle_good", "reaction"), ("speak_good", "speaking"), ("finger_heart", "action")):
        await register_clip(
            db, character_id=5, clip_key=key, key=f"api-svc/characters/5/calls/s3__{key}/original.mp4",
            size=1, is_video=True, stage=3, status="live", mood="good",
            slots=[{"play_type": play_type, "mood_from": "good" if play_type == "reaction" else None}],
        )


async def _by_generation(db):
    rows = (await db.scalars(select(CharacterClip).options(selectinload(CharacterClip.slots)))).all()
    return {(c.clip_key, c.generation): c for c in rows}


async def test_draft_registers_without_touching_the_live_set(db):
    await _seed(db)
    line = await apply_set(db, _set("draft"), dry_run=False)
    assert "3편 draft" in line
    clips = await _by_generation(db)
    new = clips[("glad_good", "e51")]
    assert new.status == "draft" and new.mood == "good"
    assert [s.play_type for s in new.slots] == ["reaction"] and new.slots[0].mood_from == "good"
    assert new.meta["emotion"] == "glad" and new.source == "image-pipeline:emotion51"
    assert clips[("sorry_bad", "e51")].slots[0].mood_from == "bad"
    assert clips[("idle_good", "e51")].slots[0].mood_from is None
    assert all(c.status == "live" for (k, g), c in clips.items() if g == "v1")
    # 같은 clip_key(idle_good)라도 세대가 다르면 별개 행이고 S3 키도 다르다
    assert asset_key(5, 3, "idle_good", "e51").endswith("/calls/s3__idle_good__e51/original.mp4")
    assert asset_key(5, 1, "idle_good", "e51").endswith("/calls/idle_good__e51/original.mp4")


async def test_live_retires_old_idle_and_reactions_but_keeps_speaking_and_actions(db):
    await _seed(db)
    await apply_set(db, _set("draft"), dry_run=False)
    line = await apply_set(db, _set("live"), dry_run=False)
    assert "내림 2" in line
    clips = await _by_generation(db)
    assert clips[("idle_good", "v1")].status == "retired"
    assert clips[("giggle_good", "v1")].status == "retired"
    assert clips[("giggle_good", "v1")].meta["retired_by"] == "e51@s3"
    assert clips[("speak_good", "v1")].status == "live"
    assert clips[("finger_heart", "v1")].status == "live"
    assert all(c.status == "live" for (k, g), c in clips.items() if g == "e51")

    served = await call_clips(db, 5, stage=3)
    keys = {c["clip_key"] for group in served.values() if isinstance(group, list) for c in group}
    keys |= {c["clip_key"] for group in served.values() if isinstance(group, dict) for v in group.values() for c in v}
    assert {"glad_good", "sorry_bad", "speak_good"} <= keys and "giggle_good" not in keys

    # 다시 돌려도 같다
    assert "내림 0" in await apply_set(db, _set("live"), dry_run=False)


async def test_back_to_draft_restores_exactly_what_it_retired(db):
    await _seed(db)
    await apply_set(db, _set("live"), dry_run=False)
    line = await apply_set(db, _set("draft"), dry_run=False)
    assert "되살림 2" in line
    clips = await _by_generation(db)
    assert all(c.status == "live" for (k, g), c in clips.items() if g == "v1")
    assert "retired_by" not in (clips[("giggle_good", "v1")].meta or {})
    assert all(c.status == "draft" for (k, g), c in clips.items() if g == "e51")


async def test_missing_stage_is_skipped(db):
    line = await apply_set(db, _set("live"), dry_run=False)
    assert line.startswith("skip")


@pytest.mark.parametrize("patch, message", [
    ({"status": "retired"}, "draft or live"),
    ({"stage": 4}, "1..3"),
    ({"generation": "e/51"}, "generation"),
    ({"clips": [{"clip_key": "a", "play_type": "followup", "mood": "good"}]}, "idle or reaction"),
    ({"clips": [{"clip_key": "a", "play_type": "reaction", "mood": "good"}]}, "mood_from"),
    ({"clips": [{"clip_key": "a", "play_type": "reaction", "mood": "good", "mood_from": "good", "pick_role": "x"}]}, "pick_role"),
    ({"status": "live", "clips": [{"clip_key": "a", "play_type": "reaction", "mood": "good", "mood_from": "good"}]}, "needs idle"),
])
def test_manifest_is_rejected_before_anything_is_written(tmp_path, patch, message):
    item = {**_set(), **patch}
    path = tmp_path / "call_clips.json"
    path.write_text(json.dumps({"version": 1, "sets": [item]}))
    with pytest.raises(ValueError, match=message):
        load_manifest(path)


def test_repo_manifest_is_valid():
    load_manifest()


async def test_set_specific_guide_text_and_role_reach_the_picker_pool(db):
    from app.services.character import clip_taxonomy

    await _seed(db)
    await apply_set(db, _set("live"), dry_run=False)
    clips = await _by_generation(db)
    glad = clips[("glad_good", "e51")]
    assert glad.use_when == "하은 3단계 — 오랜만에 연락이 와서 반가울 때"
    assert glad.pick_role == "emotion"
    # 문구를 안 준 편은 비어 있고 공용 문구로 떨어진다
    assert clips[("sorry_bad", "e51")].use_when is None
    assert clip_taxonomy.clip_use_when("sorry_bad", None) == clip_taxonomy.use_when("sorry_bad")
    assert clips[("idle_good", "e51")].pick_role is None

    served = await call_clips(db, 5, stage=3)
    item = next(c for c in served["reaction"] if c["clip_key"] == "glad_good")
    assert item["use_when"] == glad.use_when and item["pick_role"] == "emotion"


def test_clip_row_overrides_name_based_classification():
    from app.services.character import clip_taxonomy

    # 이름으로는 특별 행동인 키도 행이 emotion 이라 하면 감정 후보다 — 세트에만 있는 이름
    assert clip_taxonomy.mode("blush_twirl_good") == "special"
    assert clip_taxonomy.clip_mode("blush_twirl_good", "emotion") == "emotion"
    # 반대로 감정 이름이라도 행이 special 이면 행동 버튼으로 간다
    assert clip_taxonomy.clip_mode("glad_good", "special") == "special"
    # 비어 있으면 예전과 같다
    assert clip_taxonomy.clip_mode("glad_good", None) == "emotion"
    # idle·speaking 은 행이 뭐라 해도 구조 부품이다
    assert clip_taxonomy.clip_mode("idle_good", "emotion") == "structural"
    assert clip_taxonomy.clip_use_when("glad_good", "  ") == clip_taxonomy.use_when("glad_good")
