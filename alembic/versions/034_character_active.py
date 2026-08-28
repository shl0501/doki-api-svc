"""character.is_active — 기존 행은 활성 유지, 이후 행은 비활성으로 시작한다.

api-server dev 의 `030_character_active` 를 로컬 체인 번호로 옮긴 것이다.

캐릭터를 만든다고 바로 서비스에 나가면 안 된다. chat-svc 에 콘텐츠가 발행됐는지
확인한 뒤에 열어야 하는데, 지금까지는 그 상태를 담을 자리가 없었다.
"""

import sqlalchemy as sa
from alembic import op

revision = "034_character_active"
down_revision = "033_chat_stream_turn"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # 기존 행 백필: server_default=true 로 추가해 이미 서비스 중인 캐릭터를 살린다.
    op.add_column(
        "character",
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
    )
    # 이후 삽입분은 비활성이 기본이다.
    op.alter_column("character", "is_active", server_default=sa.false())


def downgrade() -> None:
    op.drop_column("character", "is_active")
