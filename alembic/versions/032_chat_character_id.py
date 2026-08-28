"""character.chat_character_id — chat-svc 위임 매핑을 코드에서 원장으로 옮긴다.

지금까지 매핑은 `chat_svc.CHARACTER_MAP` 이라는 코드 상수였다. 대화 SSE 는 이 값을
요청 경로에서 봐야 하는데, 코드 상수는 배포 없이 못 고친다. 컬럼으로 내리면서
현재 상수에 있는 세 줄을 그대로 옮겨 심는다 — 옮기는 시점에 동작이 바뀌면 안 된다.
"""

import sqlalchemy as sa
from alembic import op

revision = "032_chat_character_id"
down_revision = "031_stage_story"
branch_labels = None
depends_on = None

#: 이관 시점의 chat_svc.CHARACTER_MAP. 여기 넣은 뒤로는 이 표를 늘리지 않는다.
_SEED = {2: "lee-seoyeon", 5: "lee-haeun", 6: "han-somin"}


def upgrade() -> None:
    op.add_column("character", sa.Column("chat_character_id", sa.String(100), nullable=True))
    op.create_unique_constraint(
        "uq_character_chat_character_id", "character", ["chat_character_id"]
    )
    character = sa.table(
        "character",
        sa.column("id", sa.BigInteger),
        sa.column("chat_character_id", sa.String),
    )
    for character_id, slug in _SEED.items():
        op.execute(
            character.update()
            .where(character.c.id == character_id)
            .values(chat_character_id=slug)
        )


def downgrade() -> None:
    op.drop_constraint("uq_character_chat_character_id", "character", type_="unique")
    op.drop_column("character", "chat_character_id")
