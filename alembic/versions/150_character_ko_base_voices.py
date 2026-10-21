"""캐릭터 7명의 한국어 목소리를 ko base Voice 로 바꾼다.

왜: 지금까지 한국어 캐릭터는 모두 1-ai 하나(61a12029…)로 말했다. 2026-10-21 Fish 한국어 base 15개를
voice-svc 에 올렸고(ko-F-1~10·ko-M-1~5, base 하나 생성 방식), 사용자가 캐릭터마다 하나씩 골랐다
(2026-10-22). 캐릭터↔Voice 연결의 정본은 여기(ADR-0025 묶음)다.

캐릭터 번호는 환경마다 다를 수 있어 **이름으로 찾는다.** 없거나 같은 이름이 여럿이면 건너뛴다.
- 묶음(character.voice_id)이 없거나 다른 캐릭터와 같이 쓰는 묶음이면 그 캐릭터만의 새 묶음(이름=handle)을
  만든다 — 남의 목소리를 같이 바꾸지 않는다.
- 묶음의 ko 행을 고른 Voice UUID 로 둔다(없으면 넣는다). 다른 언어 행은 건드리지 않는다.

**순서:** 이 UUID 들은 voice-svc seed(voice-svc #21)로 들어간다. 환경의 voice-svc 가 그 seed 를 가진 뒤에
이 리비전이 돌아야 통화가 409/400 없이 열린다(dev 는 이미 있다 — prod 는 voice-svc 승격이 먼저).

downgrade 는 1-ai 로 되돌리지 않는다 — 운영자가 이후 바꾼 값을 덮을 수 있어서다(no-op).

Revision ID: 150_character_ko_base_voices
Revises: 149_android_content_switches
Create Date: 2026-10-22
"""

import sqlalchemy as sa
from alembic import op


revision = "150_character_ko_base_voices"
down_revision = "149_android_content_switches"
branch_labels = None
depends_on = None

# (캐릭터 이름, voice-svc Voice 이름 — 기록용, Voice UUID)
VOICES = [
    ("이서연", "ko-F-2", "fe81ff18-34a4-4628-8c41-f5bbd8650c94"),
    ("서지안", "ko-F-4", "0b2ffbe4-4eb5-45a4-8c91-6468df1e886d"),
    ("박세라", "ko-F-5", "f313d247-851d-4ad0-b474-55096cd58f34"),
    ("남규리", "ko-F-10", "3c084d4f-d510-4694-8a42-6fd356a8eb23"),
    ("강하린", "ko-F-8", "1781c23f-22be-43bd-9738-d0161a7e845d"),
    ("윤서린", "ko-F-9", "9e0e0540-5619-46a9-b24f-10b3d4a682c9"),
    ("정다온", "ko-F-3", "8270c0b3-c1d9-4e09-9558-25761a2d68c8"),
]


def upgrade() -> None:
    bind = op.get_bind()
    # seed 묶음이 id 를 직접 넣어 시퀀스가 뒤처져 있을 수 있다(139 와 같은 처리).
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
            bundle_id = bind.execute(
                sa.text("INSERT INTO character_voice (name) VALUES (:name) RETURNING id"),
                {"name": handle or name},
            ).scalar_one()
            if shared:
                # 같이 쓰던 묶음의 다른 언어 행은 그대로 가져온다 — 바꾸는 것은 ko 하나다.
                bind.execute(sa.text(
                    "INSERT INTO character_voice_language (character_voice_id, language, voice_id) "
                    "SELECT :new, language, voice_id FROM character_voice_language "
                    "WHERE character_voice_id = (SELECT voice_id FROM \"character\" WHERE id = :cid) "
                    "AND language <> 'ko'"
                ), {"new": bundle_id, "cid": character_id})
            bind.execute(
                sa.text('UPDATE "character" SET voice_id = :bundle WHERE id = :cid'),
                {"bundle": bundle_id, "cid": character_id},
            )
        bind.execute(sa.text(
            "INSERT INTO character_voice_language (character_voice_id, language, voice_id) "
            "VALUES (:bundle, 'ko', :voice) "
            "ON CONFLICT (character_voice_id, language) DO UPDATE SET voice_id = EXCLUDED.voice_id"
        ), {"bundle": bundle_id, "voice": voice_uuid})


def downgrade() -> None:
    """되돌리지 않는다 — 이전 값(1-ai)을 다시 넣으면 운영자가 이후 고른 목소리를 덮는다."""
