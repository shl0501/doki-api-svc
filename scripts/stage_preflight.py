"""Read-only checks shared by migration 061 and the maintenance preflight CLI."""
from __future__ import annotations
import json
from sqlalchemy import create_engine, text

CHECKS = {
    "settlement_identity_conflict": "SELECT run_id FROM chat_run_finalization WHERE settlement ? 'chapter_uid' AND settlement ? 'stage_uid' AND settlement->'chapter_uid' IS DISTINCT FROM settlement->'stage_uid'",
    "stage_without_chapter": "SELECT s.id FROM character_stage s LEFT JOIN character_chapter c ON c.character_id=s.character_id AND c.number=s.stage_no WHERE c.id IS NULL",
    "stage_duplicates": "SELECT character_id, stage_no, count(*) FROM character_stage GROUP BY character_id, stage_no HAVING count(*)>1",
    "chapter_duplicates": "SELECT character_id, number, count(*) FROM character_chapter GROUP BY character_id, number HAVING count(*)>1",
    "uid_duplicates": "SELECT chapter_uid, count(*) FROM character_chapter GROUP BY chapter_uid HAVING count(*)>1",
    "invalid_chapter": "SELECT id FROM character_chapter WHERE chapter_uid IS NULL OR number<1 OR mode NOT IN ('CHAPTER','FREE_CHAT') OR entry_stage NOT IN ('STRANGER','ACQUAINTANCE','FLIRTING','DATING') OR (mode='FREE_CHAT') != (turn_limit IS NULL) OR turn_limit<1",
    "mode_conflict": "SELECT s.id FROM character_stage s JOIN character_chapter c ON c.character_id=s.character_id AND c.number=s.stage_no WHERE NOT ((s.kind='relationship' AND c.mode='CHAPTER') OR (s.kind='bonus' AND c.mode='FREE_CHAT'))",
    "media_scope": "SELECT id FROM character_media WHERE (usage_type IN ('stage_preview','stage_photo','stage_success','stage_fail')) != (stage IS NOT NULL)",
    "intro_duplicates": "SELECT character_id, stage_no, page_no FROM character_stage_intro GROUP BY character_id,stage_no,page_no HAVING count(*)>1",
}
for table, column in (("character_clip", "stage"), ("character_media", "stage"), ("character_stage_intro", "stage_no")):
    CHECKS[table + "_missing_stage"] = f"SELECT x.id FROM {table} x LEFT JOIN character_chapter c ON c.character_id=x.character_id AND c.number=x.{column} WHERE x.{column} IS NOT NULL AND c.id IS NULL"

def inspect_transition(connection):
    errors = {}
    for name, sql in CHECKS.items():
        rows = connection.execute(text(sql)).mappings().all()
        if rows:
            errors[name] = [dict(row) for row in rows]
    return errors

def assert_transition(connection):
    errors = inspect_transition(connection)
    if errors:
        raise RuntimeError("Stage consolidation preflight failed: " + json.dumps(errors, default=str, ensure_ascii=False))

def main():
    import os
    url = os.environ.get("STAGE_PREFLIGHT_DATABASE_URL")
    if not url:
        raise SystemExit("STAGE_PREFLIGHT_DATABASE_URL is required (read-only connection recommended)")
    with create_engine(url).connect() as connection:
        errors = inspect_transition(connection)
        print(json.dumps({"ok": not errors, "errors": errors}, default=str, ensure_ascii=False))
    raise SystemExit(1 if errors else 0)

if __name__ == "__main__":
    main()
