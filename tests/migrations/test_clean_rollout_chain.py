from pathlib import Path
from runpy import run_path


ROOT = Path(__file__).parents[2]
VERSIONS = ROOT / "alembic/versions"


def _migration(filename: str) -> dict:
    return run_path(str(VERSIONS / filename))


def test_uid_runtime_precedes_moderation():
    moderation = _migration("041_moderation.py")
    assert moderation["revision"] == "041_moderation"
    assert moderation["down_revision"] == "040_character_uid_runtime"


def test_main_migrations_follow_member_profile_without_resume_revision():
    voice_repair = _migration("044_voice_set_repair.py")
    stage_intro = _migration("045_stage_intro.py")
    opening_audio = _migration("046_opening_audio.py")
    assert voice_repair["down_revision"] == "042_member_profile"
    assert stage_intro["down_revision"] == "044_voice_set_repair"
    assert opening_audio["down_revision"] == "045_stage_intro"
    assert not (VERSIONS / "043_resumable_video_call.py").exists()
