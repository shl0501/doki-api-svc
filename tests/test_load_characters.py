"""캐릭터 등록 잡의 정의 파일과 배포 순서 — DB 없이 확인한다."""

from __future__ import annotations

import importlib.util
from pathlib import Path

import yaml

from scripts import load_characters

ROOT = Path(__file__).resolve().parents[1]
ROLES = ROOT / "deploy" / "roles.yaml"


def _migration(name: str):
    spec = importlib.util.spec_from_file_location(name, ROOT / "alembic" / "versions" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_definition_matches_the_registration_migration() -> None:
    """139 가 등록한 환경(dev)과 이 잡이 등록할 환경(prod)이 같은 캐릭터·단계 uid 를 갖는다."""
    (daon,) = [d for d in load_characters.load_definitions() if d["handle"] == "jung-daon"]
    migration = _migration("139_register_jung_daon")
    assert daon["handle"] == migration.HANDLE
    assert load_characters.character_uid(daon["handle"]) == migration.CHARACTER_UID
    assert [
        (s["stage_no"], s["mode"], s["entry_relationship_stage"], s["display_name"], s["title"], s["goal"], s["turn_limit"])
        for s in daon["stages"]
    ] == list(migration.STAGES)


def test_characters_job_runs_after_seed_and_before_media_jobs() -> None:
    jobs = [j["name"] for j in yaml.safe_load(ROLES.read_text(encoding="utf-8"))["jobs"]]
    at = jobs.index("characters")
    assert jobs.index("seed") < at
    for media_job in ("stage-intro-panels", "call-clips", "profile-photos", "character-media"):
        assert at < jobs.index(media_job), media_job


def test_new_characters_are_listed_in_home_chips() -> None:
    """2026-11-06 등록분은 정의 파일에 홈 칩이 적혀 있다(157 은 그때 있던 캐릭터만 넣었다)."""
    chips = {d["handle"]: d.get("categories", []) for d in load_characters.load_definitions()}
    assert chips["seo-doha"] == chips["baek-ijun"] == chips["kwon-taeyun"] == ["male"]
    assert chips["yoon-chaei"] == ["anime", "female"]
    assert chips["cha-yugeon"] == ["anime", "male"]
    known = {"male", "female", "anime", "other"}
    assert all(set(c) <= known for c in chips.values())
