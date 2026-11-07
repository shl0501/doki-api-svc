"""통화 영상 세트 적재 잡 — 등록·공개 시 옛 세트 내리기·되돌리기·목록 검증·원천 이름으로 멱등."""

import json

import pytest
from sqlalchemy import select
from sqlalchemy.orm import selectinload

from app.models.character.character import Character
from app.models.character.character_clip import CharacterClip
from app.models.character.character_stage import CharacterStage
from app.models.media.file_store import FileStore
from app.services.character.clip import call_clips, register_clip
from app.services.storage import keys, s3
from scripts import load_call_clips
from scripts.load_call_clips import apply_set, clip_source_ref, load_manifest


@pytest.fixture(autouse=True)
def uploads(tmp_path, monkeypatch):
    """목록의 파일("x", 10바이트)을 임시 폴더에 두고, S3 에 올린 키를 모은다."""
    (tmp_path / "x").write_bytes(b"0123456789")
    monkeypatch.setattr(load_call_clips, "ROOT", tmp_path)
    put: list[str] = []
    monkeypatch.setattr(s3, "put_bytes", lambda _client, *, key, content, content_type: put.append(key))
    return put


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
    line = await apply_set(db, _set("draft"), dry_run=False, s3_client=None)
    assert "3편 draft" in line
    clips = await _by_generation(db)
    new = clips[("glad_good", "e51")]
    assert new.status == "draft" and new.mood == "good"
    assert [s.play_type for s in new.slots] == ["reaction"] and new.slots[0].mood_from == "good"
    assert new.meta["emotion"] == "glad" and new.source == "image-pipeline:emotion51"
    assert clips[("sorry_bad", "e51")].slots[0].mood_from == "bad"
    assert clips[("idle_good", "e51")].slots[0].mood_from is None
    assert all(c.status == "live" for (k, g), c in clips.items() if g == "v1")
    # 같은 clip_key(idle_good)라도 세대가 다르면 별개 행이고 원천 이름도 다르다
    assert clip_source_ref(5, 3, "idle_good", "e51") == "api-svc/characters/5/calls/s3__idle_good__e51/original.mp4"
    assert clip_source_ref(5, 1, "idle_good", "e51") == "api-svc/characters/5/calls/idle_good__e51/original.mp4"


async def _files(db, generation="e51"):
    rows = await db.execute(
        select(CharacterClip.clip_key, FileStore.key, FileStore.source_ref)
        .join(FileStore, FileStore.media_id == CharacterClip.media_id)
        .where(CharacterClip.generation == generation)
    )
    return {clip_key: (key, source_ref) for clip_key, key, source_ref in rows}


async def test_new_clips_go_to_random_protected_places_and_rerun_uploads_nothing(db, uploads):
    await _seed(db)
    await apply_set(db, _set("draft"), dry_run=False, s3_client=None)
    files = await _files(db)
    assert len(files) == 3 and sorted(uploads) == sorted(key for key, _ in files.values())
    for clip_key, (key, source_ref) in files.items():
        asset = keys.asset_of(key)
        assert asset is not None and asset.access == keys.PROTECTED and asset.character_id == 5
        # 자리에서 읽히는 것이 없다 — 이름은 원천 이름에만 있다
        assert clip_key not in key and "__" not in key
        assert source_ref == clip_source_ref(5, 3, clip_key, "e51")
    assert len({key for key, _ in files.values()}) == 3

    uploads.clear()
    await apply_set(db, _set("live"), dry_run=False, s3_client=None)
    assert uploads == []
    assert await _files(db) == files
    assert len((await db.scalars(select(FileStore))).all()) == 4 + 3


async def test_clip_loaded_before_the_key_change_is_recognised_by_its_source_ref(db, uploads, tmp_path):
    """옛 구조 키로 적재돼 있던 행(마이그레이션이 source_ref = key 로 채웠다)은 다시 올리지 않는다."""
    await _seed(db)
    old = {}
    for clip in _set()["clips"]:
        ref = clip_source_ref(5, 3, clip["clip_key"], "e51")
        old[clip["clip_key"]] = (ref, ref)
        await register_clip(db, character_id=5, clip_key=clip["clip_key"], key=ref, source_ref=ref, size=10,
                            is_video=True, stage=3, generation="e51")
    (tmp_path / "x").unlink()  # 레포에서 파일을 지운 뒤에도 통과한다

    await apply_set(db, _set("live"), dry_run=False, s3_client=None)
    assert uploads == []
    assert await _files(db) == old


async def test_missing_file_stops_the_set_before_anything_is_uploaded(db, uploads, tmp_path):
    await _seed(db)
    clips = _set()["clips"]
    clips[2]["file"] = "gone"
    with pytest.raises(RuntimeError, match="file missing"):
        await apply_set(db, _set("draft", clips), dry_run=False, s3_client=None)
    assert uploads == []
    clips[2].update(file="x", size_byte=11)
    with pytest.raises(RuntimeError, match="size mismatch"):
        await apply_set(db, _set("draft", clips), dry_run=False, s3_client=None)
    assert uploads == []


async def test_set_whose_files_were_removed_is_skipped_where_it_was_never_loaded(db, uploads, tmp_path):
    await _seed(db)
    (tmp_path / "x").unlink()
    line = await apply_set(db, {**_set("live"), "files_removed": "2026-10-16"}, dry_run=False, s3_client=None)
    assert line.startswith("skip") and uploads == []
    assert ("glad_good", "e51") not in await _by_generation(db)


async def test_set_whose_files_were_removed_still_passes_where_it_was_loaded(db, uploads, tmp_path):
    await _seed(db)
    await apply_set(db, _set("live"), dry_run=False, s3_client=None)
    (tmp_path / "x").unlink()
    line = await apply_set(db, {**_set("live"), "files_removed": "2026-10-16"}, dry_run=False, s3_client=None)
    assert not line.startswith("skip")


async def test_dry_run_reports_pending_uploads_without_uploading(db, uploads):
    await _seed(db)
    assert "올릴 영상 3" in await apply_set(db, _set("draft"), dry_run=True, s3_client=None)
    assert uploads == [] and "e51" not in {g for _, g in await _by_generation(db)}


async def test_handle_set_resolves_environment_character_id(db, uploads):
    await _seed(db)
    item = _set("draft")
    item.pop("character_id")
    item["character_handle"] = "lee-haeun"
    assert "character 5 stage 3" in await apply_set(db, item, dry_run=True, s3_client=None)
    assert uploads == []


async def test_reregistering_metadata_keeps_the_source_ref(db):
    await _seed(db)
    await register_clip(db, character_id=5, clip_key="a", key="k1", source_ref="ref-a", size=1, is_video=True, stage=3)
    await register_clip(db, character_id=5, clip_key="a", key="k1", size=2, is_video=True, stage=3)
    assert (await db.scalar(select(FileStore.source_ref).where(FileStore.key == "k1"))) == "ref-a"
    # 파일이 바뀌면(키가 달라지면) 원천 이름도 따라 바뀐다 — 화면에서 올린 파일은 이름이 없다
    await register_clip(db, character_id=5, clip_key="a", key="k2", size=3, is_video=True, stage=3)
    assert (await db.scalar(select(FileStore.source_ref).where(FileStore.key == "k2"))) is None


async def test_live_retires_old_idle_and_reactions_but_keeps_speaking_and_actions(db):
    await _seed(db)
    await apply_set(db, _set("draft"), dry_run=False, s3_client=None)
    line = await apply_set(db, _set("live"), dry_run=False, s3_client=None)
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
    assert "내림 0" in await apply_set(db, _set("live"), dry_run=False, s3_client=None)


async def test_retire_all_play_types_also_retires_speaking_and_actions(db):
    await _seed(db)
    item = {**_set("live"), "retire_all_play_types": True}
    assert "내림 4" in await apply_set(db, item, dry_run=False, s3_client=None)
    clips = await _by_generation(db)
    assert all(c.status == "retired" for (k, g), c in clips.items() if g == "v1")
    # draft 로 되돌리면 전부 되살린다
    assert "되살림 4" in await apply_set(db, {**item, "status": "draft"}, dry_run=False, s3_client=None)


def _special_set():
    return {
        "character_id": 5, "stage": 3, "generation": "sa1", "status": "live",
        "retire_other_generations": False,
        "clips": [
            {"clip_key": "sa_touch_cheek_poke", "file": "x", "size_byte": 10, "play_type": "reaction",
             "mood": "good", "mood_from": "good", "pick_role": "special", "action_category": "touch",
             "title": "볼콕", "duration": 6},
            {"clip_key": "sa_allure_lip_bite", "file": "x", "size_byte": 10, "play_type": "reaction",
             "mood": "good", "mood_from": "good", "pick_role": "special", "action_category": "sexy",
             "title": "입술 깨물기", "duration": 6},
        ],
    }


async def test_special_set_keeps_its_tab_and_survives_emotion_set_redeploys(db):
    await _seed(db)
    await apply_set(db, _special_set(), dry_run=False, s3_client=None)
    # 감정 세트는 배포마다 다시 돈다. 전부 내리기여도 특별행동은 남는다.
    await apply_set(db, {**_set("live"), "retire_all_play_types": True}, dry_run=False, s3_client=None)
    clips = await _by_generation(db)
    poke, bite = clips[("sa_touch_cheek_poke", "sa1")], clips[("sa_allure_lip_bite", "sa1")]
    assert poke.status == bite.status == "live"
    assert (poke.action_category, bite.action_category) == ("touch", "sexy")
    assert poke.pick_role == "special"


async def test_special_fix_generation_retires_only_the_same_keys_and_draft_restores_them(db, uploads):
    await _seed(db)
    await apply_set(db, _special_set(), dry_run=False, s3_client=None)
    fixed = {**_special_set(), "generation": "sa2", "supersede_special_keys": True,
             "clips": [{**_special_set()["clips"][0], "title": "볼 콕(고침)"}]}
    line = await apply_set(db, fixed, dry_run=False, s3_client=None)
    assert "내림 1" in line
    clips = await _by_generation(db)
    assert clips[("sa_touch_cheek_poke", "sa1")].status == "retired"
    assert clips[("sa_touch_cheek_poke", "sa2")].status == "live"
    assert clips[("sa_allure_lip_bite", "sa1")].status == "live"
    # 새 세대라 원천 이름이 달라 영상이 새로 올라간다
    assert len(uploads) == 3
    await apply_set(db, {**fixed, "status": "draft"}, dry_run=False, s3_client=None)
    clips = await _by_generation(db)
    assert clips[("sa_touch_cheek_poke", "sa1")].status == "live"


async def test_fixed_emotion_keys_replace_only_those_clips_and_survive_redeploys(db, uploads):
    await _seed(db)
    emotion = {**_set("live"), "retire_all_play_types": True}
    await apply_set(db, emotion, dry_run=False, s3_client=None)
    fixed = {"character_id": 5, "stage": 3, "generation": "e51i2", "status": "live", "supersede_keys": True,
             "clips": [{**_set()["clips"][0], "title": "기본 대기(고침)"}]}
    line = await apply_set(db, fixed, dry_run=False, s3_client=None)
    assert "내림 1" in line
    # 배포마다 감정 세트가 먼저 돌고 고친 세대가 뒤에 돈다
    await apply_set(db, emotion, dry_run=False, s3_client=None)
    await apply_set(db, fixed, dry_run=False, s3_client=None)
    clips = await _by_generation(db)
    assert clips[("idle_good", "e51")].status == "retired"
    assert clips[("idle_good", "e51i2")].status == "live"
    assert clips[("glad_good", "e51")].status == clips[("sorry_bad", "e51")].status == "live"
    served = await call_clips(db, 5, stage=3)
    assert [c["title"] for c in served["idle"]["good"]] == ["기본 대기(고침)"]


async def test_back_to_draft_restores_exactly_what_it_retired(db):
    await _seed(db)
    await apply_set(db, _set("live"), dry_run=False, s3_client=None)
    line = await apply_set(db, _set("draft"), dry_run=False, s3_client=None)
    assert "되살림 2" in line
    clips = await _by_generation(db)
    assert all(c.status == "live" for (k, g), c in clips.items() if g == "v1")
    assert "retired_by" not in (clips[("giggle_good", "v1")].meta or {})
    assert all(c.status == "draft" for (k, g), c in clips.items() if g == "e51")


async def test_missing_stage_is_skipped(db):
    line = await apply_set(db, _set("live"), dry_run=False, s3_client=None)
    assert line.startswith("skip")


@pytest.mark.parametrize("patch, message", [
    ({"status": "retired"}, "draft or live"),
    ({"stage": 4}, "1..3"),
    ({"generation": "e/51"}, "generation"),
    ({"clips": [{"clip_key": "a", "play_type": "followup", "mood": "good"}]}, "idle or reaction"),
    ({"clips": [{"clip_key": "a", "play_type": "reaction", "mood": "good"}]}, "mood_from"),
    ({"clips": [{"clip_key": "a", "play_type": "reaction", "mood": "good", "mood_from": "good", "pick_role": "x"}]}, "pick_role"),
    ({"status": "live", "clips": [{"clip_key": "a", "play_type": "reaction", "mood": "good", "mood_from": "good"}]}, "needs idle"),
    ({"clips": [{"clip_key": "a", "play_type": "reaction", "mood": "good", "mood_from": "good", "action_category": "allure"}]}, "action_category"),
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
    await apply_set(db, _set("live"), dry_run=False, s3_client=None)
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


async def test_retire_legacy_special_hides_old_special_clips_and_actions(db):
    from app.models.character.character_action import CharacterAction
    from app.models.media.media import Media

    await _seed(db)
    # 옛 64편 세트의 애교(이름으로만 특별행동)와 단계 없는 옛 행동 버튼
    await register_clip(
        db, character_id=5, clip_key="aegyo_bbuing", key="api-svc/characters/5/calls/s3__aegyo_bbuing/original.mp4",
        size=1, is_video=True, stage=3, status="live", mood="good",
        slots=[{"play_type": "followup", "mood_from": "good"}],
    )
    media = Media(media_type="video")
    db.add(media)
    await db.flush()
    db.add(CharacterAction(character_id=5, media_id=media.id, label="손하트", is_active=True))
    await db.flush()

    line = await apply_set(db, {**_special_set(), "retire_legacy_special": True}, dry_run=False, s3_client=None)
    assert "옛 행동 끔 1" in line
    clips = await _by_generation(db)
    assert clips[("aegyo_bbuing", "v1")].status == "retired"
    # 감정 세트(대기·반응)는 그대로다
    assert clips[("giggle_good", "v1")].status == clips[("idle_good", "v1")].status == "live"
    assert clips[("sa_touch_cheek_poke", "sa1")].status == "live"
    assert not (await db.scalars(select(CharacterAction.is_active))).all()[0]
    # 매 배포 다시 돌아도 같은 결과(멱등)
    line = await apply_set(db, {**_special_set(), "retire_legacy_special": True}, dry_run=False, s3_client=None)
    assert "내림 0" in line
