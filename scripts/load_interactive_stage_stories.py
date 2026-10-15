"""Load the approved stage preludes; defaults to a read-only preview.

The bundle holds one entry per (character, stage, locale). `locale` defaults to `ko`.
A stage whose photos are not produced yet sets `photos_pending` and carries no PHOTO panel.
A PHOTO panel may carry `profile: {"name": str, "status": str | null}` — her messenger
profile photo. It still counts as one of the stage's three photos.

The deploy job applies the same bundle through `scripts.load_stage_intro_panels`.

python -m scripts.load_interactive_stage_stories --apply --backup /path/to/intro-backup.json
"""
import argparse
import json
from pathlib import Path

from sqlalchemy import create_engine, delete, select, update

from app.api.schemas.character import StageIntroPanel
from app.config import get_settings
from app.models.character.character import Character
from app.models.character.character_stage import CharacterStage
from app.models.character.character_stage_intro_panel import CharacterStageIntroPanel as Panel, IntroPanelType
from app.models.member.content_locale import SUPPORTED_CONTENT_LOCALES

DEFAULT_FILE = Path(__file__).resolve().parents[1] / "data/approved_stage_stories.json"


def load_document(path: Path = DEFAULT_FILE) -> dict:
    document = json.loads(path.read_text())
    seen = set()
    for stage in document["stages"]:
        locale = stage.get("locale", "ko")
        if locale not in SUPPORTED_CONTENT_LOCALES:
            raise ValueError(f"unsupported locale: {stage['character_handle']} / {stage['stage_no']} / {locale}")
        key = (stage["character_handle"], stage["stage_no"], locale)
        if key in seen:
            raise ValueError(f"duplicate stage: {key}")
        seen.add(key)
        panels = [StageIntroPanel.model_validate(p) for p in stage["panels"]]
        if [p.no for p in panels] != list(range(1, len(panels) + 1)):
            raise ValueError(f"unordered panel numbers: {key}")
        if any(p.type not in IntroPanelType.ALL for p in panels):
            raise ValueError(f"unknown authored panel: {key}")
        photos = [p.image for p in panels if p.type == "PHOTO"]
        if stage.get("photos_pending"):
            if photos:
                raise ValueError(f"photos_pending stage must not carry photos: {key}")
        elif len(photos) != 3 or len(set(photos)) != 3:
            raise ValueError(f"exactly 3 different photos required: {key}")
        if panels[-1].type != "ARRIVAL":
            raise ValueError(f"last panel must be ARRIVAL: {key}")
        frames = [p for p in panels if p.presentation]
        if len(frames) > 1:
            raise ValueError(f"one presentation per stage required: {key}")
        for frame in frames:
            by_no = {p.no: p for p in panels}
            if any(n not in by_no or by_no[n].type != "MONOLOGUE" for n in frame.presentation.prologue_panel_nos):
                raise ValueError(f"prologue must reference existing monologues: {key}")
        for p in panels:
            if (p.type == "PHOTO") != bool(p.image):
                raise ValueError(f"photo/image mismatch: {key}, {p.no}")
            if p.type != "PHOTO" and not (p.text or "").strip():
                raise ValueError(f"text missing: {key}, {p.no}")
            if p.type == "PHOTO" and not p.image.startswith("https://"):
                raise ValueError(f"public HTTPS image required: {key}, {p.no}")
            if p.profile is not None and p.type != "PHOTO":
                raise ValueError(f"profile belongs only to PHOTO: {key}, {p.no}")
    return document


def prepare_rows(conn, document: dict, *, skip_missing: bool = False) -> list[dict]:
    """Preflight every target before replacing any content; stage identity stays intact.

    `skip_missing` is for the deploy job: an environment that lacks a character skips it
    instead of failing the whole deploy.
    """
    result = []
    for stage in document["stages"]:
        locale = stage.get("locale", "ko")
        stage_id = conn.execute(select(CharacterStage.id).join(Character).where(
            Character.handle == stage["character_handle"], CharacterStage.stage_no == stage["stage_no"]
        )).scalar_one_or_none()
        if stage_id is None:
            if skip_missing:
                print(f"skip: {stage['character_handle']} stage {stage['stage_no']} 없음")
                continue
            raise ValueError(f"stage missing: {stage['character_handle']} / {stage['stage_no']}")
        rows = []
        for data in stage["panels"]:
            p = StageIntroPanel.model_validate(data)
            rows.append(dict(character_stage_id=stage_id, locale=locale, panel_no=p.no, panel_type=p.type,
                             text=p.text, image_url=p.image, choices=[c.model_dump() for c in p.choices] if p.choices else None,
                             label=p.label, action_text=p.action_text,
                             presentation=p.presentation.model_dump() if p.presentation else None,
                             profile=p.profile.model_dump() if p.profile else None))
        result.append(dict(stage_id=stage_id, locale=locale, story=stage["intro_story"], rows=rows))
    return result


def replace_rows(conn, prepared: list[dict]) -> None:
    for stage in prepared:
        locale = stage.get("locale", "ko")
        conn.execute(delete(Panel).where(Panel.character_stage_id == stage["stage_id"], Panel.locale == locale))
        conn.execute(Panel.__table__.insert(), stage["rows"])
        # `character_stage.intro_story` is the Korean legacy fallback; translations live only in panels.
        if locale == "ko":
            conn.execute(update(CharacterStage).where(CharacterStage.id == stage["stage_id"]).values(intro_story=stage["story"]))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--file", type=Path, default=DEFAULT_FILE)
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--backup", type=Path)
    args = parser.parse_args(argv)
    if args.apply and not args.backup:
        parser.error("--apply requires --backup; stage content must be recoverable")
    document = load_document(args.file)
    engine = create_engine(get_settings().database_url_sync, pool_pre_ping=True, hide_parameters=True)
    with engine.begin() as conn:
        prepared = prepare_rows(conn, document)
        print(f"{len(prepared)} stages / {sum(len(s['rows']) for s in prepared)} panels / {'apply' if args.apply else 'preview only'}")
        if not args.apply:
            return 0
        stage_ids = [s["stage_id"] for s in prepared]
        backup = dict(
            panels=[dict(r) for r in conn.execute(select(Panel.__table__).where(Panel.character_stage_id.in_(stage_ids))).mappings()],
            stages=[dict(r) for r in conn.execute(select(CharacterStage.id, CharacterStage.intro_story).where(CharacterStage.id.in_(stage_ids))).mappings()],
        )
        # Refuse to overwrite a previous recovery file.
        with args.backup.open("x", encoding="utf-8") as f:
            json.dump(backup, f, ensure_ascii=False, indent=2)
        replace_rows(conn, prepared)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
