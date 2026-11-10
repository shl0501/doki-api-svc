"""정다온·윤서린·남규리의 한국어 목소리를 ko-F-12·ko-F-13·ko-F-14 로 바꾼다.

왜: 2026-11-09 Fish 한국어 base 넷(ko-F-11~14)을 voice-svc seed 에 올렸고, 사용자가 ko-F-3·ko-F-9·ko-F-10
을 쓰던 세 캐릭터를 각각 ko-F-12·ko-F-13·ko-F-14 로 바꾸기로 했다(2026-11-10). 연결 방식은 150 과 같다.

캐릭터 번호는 환경마다 다를 수 있어 **이름으로 찾는다.** 없거나 같은 이름이 여럿이면 건너뛴다.
- 묶음(character.voice_id)이 없거나 다른 캐릭터와 같이 쓰는 묶음이면 그 캐릭터만의 새 묶음(이름=handle)을
  만든다 — 남의 목소리를 같이 바꾸지 않는다. 같이 쓰던 묶음의 다른 언어 행은 따라간다.
- 묶음의 ko 행을 고른 Voice UUID 로 둔다(없으면 넣는다). 다른 언어 행은 건드리지 않는다.

**순서:** 이 UUID 들은 voice-svc seed(kof12~kof14)로 들어간다. 환경의 voice-svc 가 그 seed 를 가진 뒤에
이 리비전이 돌아야 통화가 400 없이 열린다 — voice-svc 배포가 먼저다.

downgrade 는 되돌리지 않는다 — 운영자가 이후 바꾼 값을 덮을 수 있어서다(no-op).

Revision ID: 194_character_ko_voices_f12_f14
Revises: 193_content_segments
Create Date: 2026-11-10
"""

import sqlalchemy as sa
from alembic import op


revision = "194_character_ko_voices_f12_f14"
down_revision = "193_content_segments"
branch_labels = None
depends_on = None

# (캐릭터 이름, voice-svc Voice 이름 — 기록용, Voice UUID)
VOICES = [
    ("정다온", "ko-F-12", "105badef-01c2-43d8-a840-65682b91c911"),
    ("윤서린", "ko-F-13", "8f30205f-b813-4031-9008-cdbb82cf5daf"),
    ("남규리", "ko-F-14", "0fb5100a-8ad6-43a8-81c5-236e5e750846"),
]


def upgrade() -> None:
    bind = op.get_bind()
    for table in ("character_voice", "character_voice_language"):
        bind.execute(sa.text(
            f"SELECT setval(pg_get_serial_sequence('{table}', 'id'), "
            f"GREATEST((SELECT COALESCE(MAX(id), 0) FROM {table}), 1))"
        ))
    for name, _voice_name, voice_uuid in VOICES:
        rows = bind.execute(
            sa.text('SELECT id, handle, voice_id FROM "character" WHERE name = :name'),
            {"name": name},
        ).all()
        if len(rows) != 1:
            continue
        character_id, handle, bundle_id = rows[0]
        shared = bundle_id is not None and bind.execute(
            sa.text('SELECT count(*) FROM "character" WHERE voice_id = :bundle'),
            {"bundle": bundle_id},
        ).scalar_one() > 1
        if bundle_id is None or shared:
            new_bundle = bind.execute(
                sa.text("INSERT INTO character_voice (name) VALUES (:name) RETURNING id"),
                {"name": handle or name},
            ).scalar_one()
            if shared:
                bind.execute(sa.text(
                    "INSERT INTO character_voice_language (character_voice_id, language, voice_id) "
                    "SELECT :new, language, voice_id FROM character_voice_language "
                    "WHERE character_voice_id = :old AND language <> 'ko'"
                ), {"new": new_bundle, "old": bundle_id})
            bind.execute(
                sa.text('UPDATE "character" SET voice_id = :bundle WHERE id = :cid'),
                {"bundle": new_bundle, "cid": character_id},
            )
            bundle_id = new_bundle
        bind.execute(sa.text(
            "INSERT INTO character_voice_language (character_voice_id, language, voice_id) "
            "VALUES (:bundle, 'ko', :voice) "
            "ON CONFLICT (character_voice_id, language) DO UPDATE SET voice_id = EXCLUDED.voice_id"
        ), {"bundle": bundle_id, "voice": voice_uuid})


def downgrade() -> None:
    """되돌리지 않는다 — 이전 값(ko-F-3·9·10)을 다시 넣으면 운영자가 이후 고른 목소리를 덮는다."""
