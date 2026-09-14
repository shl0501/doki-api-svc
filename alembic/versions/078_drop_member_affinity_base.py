"""죽은 정산 기준값을 지운다 — `member_character.affinity_base`.

판(run)의 시작 4축을 쌍 단위 행에 적어 두던 컬럼이다. 정산의 기준값은 이제 run 을 소유하는
`chat_run_finalization.affinity_base` 하나뿐이고(059), 그 값을 읽어 델타를 내는 곳도 정산
경로(`conversation.finalization`)뿐이다. 이 컬럼을 읽고 쓰던
`relationship.start_run`·`settle_run` 은 프로덕션 호출자가 없어 함께 은퇴했다.

027 은 이력이라 그대로 두고, 새 DB 에서는 027 이 컬럼을 만들고 여기서 지운다.

downgrade 는 컬럼을 되살리되 값은 돌려주지 못한다 — 진행 중인 판의 시작값이 필요하면
`chat_run_finalization.affinity_base` 에서 읽는다.

Revision ID: 078_drop_member_affinity_base
Revises: 077_chatting_room_pair_unique
Create Date: 2026-09-14
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "078_drop_member_affinity_base"
down_revision = "077_chatting_room_pair_unique"
branch_labels = None
depends_on = None

TABLE = "member_character"
COLUMN = "affinity_base"


def upgrade() -> None:
    op.drop_column(TABLE, COLUMN)


def downgrade() -> None:
    op.add_column(
        TABLE,
        sa.Column(COLUMN, postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    )
