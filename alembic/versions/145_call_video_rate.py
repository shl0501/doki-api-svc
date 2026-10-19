"""캐릭터별 통화 영상 배속(`call.video_rate`) 처음 값.

왜: 캐릭터마다 영상 템포가 달라 하나의 배속(웹 1.25, 앱 1.4)으로는 맞지 않는다. 앱은 공개 설정
`call.video_rate` = {"characters": {"<id>": n, "<id>:<단계>": n}} 를 읽어 통화 영상 배속을 정한다
(frontend#161). 사용자가 캐릭터를 보며 정한 값을 처음 값으로 넣는다(2026-10-20).

캐릭터 번호는 환경마다 다를 수 있어 **이름으로 찾는다.** 없거나 같은 이름이 여럿이면 건너뛴다.
이미 키가 있으면(운영자가 넣었으면) 덮지 않는다. 이후 조절은 관리자 API
(`PUT /api/v1/admin/content/config/call.video_rate`) 또는 dev 웹 `/dev/video-rate` 로 한다.

Revision ID: 145_call_video_rate
Revises: 144_activate_web_character_calls
Create Date: 2026-10-20
"""

import json

import sqlalchemy as sa
from alembic import op


revision = "145_call_video_rate"
down_revision = "144_activate_web_character_calls"
branch_labels = None
depends_on = None

KEY = "call.video_rate"
DESCRIPTION = (
    '캐릭터별 통화 영상 배속 {"default": n, "characters": {"id": n, "id:단계": n}}'
    " — 단계 값이 캐릭터 값을 이긴다. 0.5~2"
)

# (캐릭터 이름, 단계 또는 None(전 단계), 배속)
RATES = [
    ("박세라", 1, 1.4),
    ("이하은", 1, 1.45),
    ("이하은", 2, 1.5),
    ("이하은", 3, 1.4),
    ("남규리", None, 1.35),
    ("강하린", None, 1.35),
    ("한지우", None, 1.35),
    ("윤서린", None, 1.35),
    ("정다온", None, 1.35),
]


def upgrade() -> None:
    bind = op.get_bind()
    exists = bind.execute(
        sa.text("SELECT 1 FROM app_config WHERE key = :key"), {"key": KEY}
    ).scalar()
    if exists:
        return
    characters: dict[str, float] = {}
    for name, stage, rate in RATES:
        ids = (
            bind.execute(sa.text('SELECT id FROM "character" WHERE name = :name'), {"name": name})
            .scalars()
            .all()
        )
        if len(ids) != 1:
            continue
        characters[f"{ids[0]}:{stage}" if stage else str(ids[0])] = rate
    if not characters:
        return
    bind.execute(
        sa.text(
            "INSERT INTO app_config (key, value, is_public, description)"
            " VALUES (:key, :value, true, :description)"
        ),
        {"key": KEY, "value": json.dumps({"characters": characters}), "description": DESCRIPTION},
    )


def downgrade() -> None:
    op.get_bind().execute(sa.text("DELETE FROM app_config WHERE key = :key"), {"key": KEY})
