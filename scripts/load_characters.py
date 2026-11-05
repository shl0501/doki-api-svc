"""캐릭터를 등록한다 — 배포 잡(characters)용.

새 캐릭터는 마이그레이션이 등록해 왔다(109·116·126·133·139). 마이그레이션은 빈 DB 에서 아무것도
하지 않는다 — 새 환경은 그 뒤에 시드가 id 를 직접 넣으므로 먼저 번호를 받으면 시드 행과 겹친다.
그래서 "새 환경에는 다음 시드 묶음에 실려 온다"고 정했는데, 묶음을 다시 뽑기 전에 환경이 생기면
그 캐릭터는 그 환경에 영영 생기지 않는다. prod 의 정다온(139)이 그렇게 빠졌다. 캐릭터가 없으니
영상·사진 잡도 "캐릭터 없음"으로 건너뛰었다.

이 잡은 시드 **뒤에** 돌아 그 문제가 없다. 시드가 id 를 넣은 뒤에 시퀀스를 맞추고 번호를 받는다.
그래서 빈 DB 조건이 필요 없다. 미디어 잡(call-clips·character-media·profile-photos)이 handle 로
캐릭터를 찾으므로 그 잡들보다 앞이다.

파일: data/characters/<handle>.json 하나가 캐릭터 하나다. 시드 묶음에 이미 있는 캐릭터는 두지 않는다.
  `categories`(선택)는 홈 칩 key 목록이다(male·female·anime·other). 처음 등록할 때만 넣는다.
  character_uid·stage_uid 는 handle 에서 만든 UUID(v5)다. 마이그레이션과 같은 규칙이라 이미
  마이그레이션으로 등록된 환경에서는 같은 캐릭터로 찾는다.

멱등: character_uid 나 handle 이 이미 있으면 아무것도 하지 않는다. 있는 행을 고치지 않는다 —
등록 뒤의 정본은 DB 다(운영자가 바꾼 값을 되돌리지 않는다). 처음 등록하면 늘 꺼진 채다
(`is_active`·`call_enabled`·`chat_enabled`). 켜는 일은 콘텐츠·음성을 확인한 뒤 따로 한다.

실행:
  uv run python -m scripts.load_characters [--dry-run]
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from uuid import NAMESPACE_URL, uuid5

import sqlalchemy as sa
from sqlalchemy import create_engine

from app.config import get_settings

DATA_DIR = Path(__file__).resolve().parents[1] / "data" / "characters"
PROFILE_FIELDS = ("name", "gender", "age", "job", "height", "hobby", "likes", "tagline", "description", "tmi")


def character_uid(handle: str) -> str:
    return str(uuid5(NAMESPACE_URL, f"https://dokilabs.com/characters/{handle}"))


def stage_uid(handle: str, stage_no: int) -> str:
    return str(uuid5(NAMESPACE_URL, f"https://dokilabs.com/characters/{handle}/stages/{stage_no}"))


def load_definitions(directory: Path = DATA_DIR) -> list[dict]:
    definitions = []
    for path in sorted(directory.glob("*.json")):
        spec = json.loads(path.read_text(encoding="utf-8"))
        if spec["handle"] != path.stem:
            raise SystemExit(f"파일 이름과 handle 이 다르다: {path.name} / {spec['handle']}")
        stage_nos = [s["stage_no"] for s in spec["stages"]]
        if stage_nos != list(range(1, len(stage_nos) + 1)):
            raise SystemExit(f"단계 번호는 1부터 빈틈없이: {path.name} {stage_nos}")
        definitions.append(spec)
    return definitions


def _sync_sequences(conn, tables: tuple[str, ...]) -> None:
    # 시드가 id 를 직접 넣어 온 표라 시퀀스가 뒤처져 있을 수 있다. 맞춰 놓고 발급받는다.
    for table in tables:
        conn.execute(sa.text(
            f"SELECT setval(pg_get_serial_sequence('{table}', 'id'), "
            f"GREATEST((SELECT COALESCE(MAX(id), 0) FROM {table}), 1))"
        ))


def register(conn, spec: dict) -> bool:
    """없으면 등록하고 True. 이미 있으면 False."""
    handle = spec["handle"]
    uid = character_uid(handle)
    exists = conn.execute(
        sa.text("SELECT 1 FROM character WHERE character_uid = :uid OR handle = :handle"),
        {"uid": uid, "handle": handle},
    ).first()
    if exists:
        return False
    _sync_sequences(conn, ("character", "character_stage", "character_voice", "character_voice_language"))

    voice_bundle_id = None
    if spec.get("voices"):
        voice_bundle_id = conn.execute(
            sa.text("INSERT INTO character_voice (name) VALUES (:name) RETURNING id"), {"name": handle}
        ).scalar_one()
        for language, voice_id in spec["voices"].items():
            conn.execute(sa.text(
                "INSERT INTO character_voice_language (character_voice_id, language, voice_id) "
                "VALUES (:bundle_id, :language, :voice_id)"
            ), {"bundle_id": voice_bundle_id, "language": language, "voice_id": voice_id})

    character_id = conn.execute(sa.text(
        "INSERT INTO character (character_uid, handle, " + ", ".join(PROFILE_FIELDS) + ", "
        "audience_rating, voice_id, call_enabled, chat_enabled, is_active) "
        "VALUES (:uid, :handle, " + ", ".join(f":{f}" for f in PROFILE_FIELDS) + ", "
        ":audience_rating, :voice_id, false, false, false) RETURNING id"
    ), {
        "uid": uid,
        "handle": handle,
        **{f: spec.get(f) for f in PROFILE_FIELDS},
        "audience_rating": spec.get("audience_rating", "ALL"),
        "voice_id": voice_bundle_id,
    }).scalar_one()

    for stage in spec["stages"]:
        conn.execute(sa.text(
            "INSERT INTO character_stage (stage_uid, character_id, stage_no, mode, entry_relationship_stage, "
            "display_name, title, goal, turn_limit) "
            "VALUES (:uid, :character_id, :stage_no, :mode, :entry, :display_name, :title, :goal, :turn_limit)"
        ), {
            "uid": stage_uid(handle, stage["stage_no"]),
            "character_id": character_id,
            "stage_no": stage["stage_no"],
            "mode": stage["mode"],
            "entry": stage["entry_relationship_stage"],
            "display_name": stage["display_name"],
            "title": stage["title"],
            "goal": stage["goal"],
            "turn_limit": stage["turn_limit"],
        })

    # 홈 칩(157). 157 은 그때 있던 캐릭터만 성별로 넣었고 애니·기타는 운영자 몫이라, 새 캐릭터는
    # 정의 파일에 적은 칩에 넣는다. 없는 칩 key 는 조용히 넘어간다(칩 표는 운영 API 가 정본).
    for key in spec.get("categories", []):
        conn.execute(sa.text(
            "INSERT INTO character_category_member (category_id, character_id) "
            "SELECT id, :character_id FROM character_category WHERE key = :key "
            "ON CONFLICT DO NOTHING"
        ), {"character_id": character_id, "key": key})
    return True


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--dry-run", action="store_true", help="쓰지 않고 무엇을 할지 출력만 한다")
    args = parser.parse_args(argv)

    definitions = load_definitions()
    engine = create_engine(get_settings().database_url_sync, pool_pre_ping=True)
    created = 0
    try:
        with engine.connect() as conn:
            with conn.begin() as tx:
                for spec in definitions:
                    if register(conn, spec):
                        created += 1
                        print(f"created: {spec['handle']} ({len(spec['stages'])} stages)")
                    else:
                        print(f"skip: 이미 있음 — {spec['handle']}")
                if args.dry_run:
                    tx.rollback()
    finally:
        engine.dispose()
    print(f"characters: {created} created, {len(definitions) - created} skipped{' (dry-run)' if args.dry_run else ''}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
