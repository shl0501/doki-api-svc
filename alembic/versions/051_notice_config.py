"""notice, app_config — 공지와 운영 설정을 DB 에 둔다. 앱 업데이트 없이 바꾼다.

배포 레포(api-server-deprecated)에서 043 으로 먼저 만들어져 운영 DB 에는 이미 있고,
정본 레포에는 없던 표다. 그래서 오늘 서버를 정본 코드로 바꾸는 순간 /notices 가
404 가 됐다. 여기서 사슬 끝에 다시 세운다.

번호를 043 이 아니라 051 로 붙인 이유: 운영 DB 는 이미 050 까지 올라가 있다.
043 자리로 끼워 넣으면 지나온 사슬과 어긋나 `alembic upgrade` 가 멈춘다.

`checkfirst=True` 로 만든다 — 운영에는 이미 있고 새 환경에는 없다. 두 경우가
같은 마이그레이션을 지나야 한다.
"""

import sqlalchemy as sa
from alembic import op

revision = "051_notice_config"
down_revision = "050_payment_legal_retention"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    sa.Table(
        "notice",
        sa.MetaData(),
        sa.Column("id", sa.BigInteger(), autoincrement=True, primary_key=True),
        sa.Column("title", sa.String(200), nullable=False),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("is_pinned", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("published", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
    ).create(bind, checkfirst=True)
    sa.Table(
        "app_config",
        sa.MetaData(),
        sa.Column("key", sa.String(100), primary_key=True),
        sa.Column("value", sa.Text(), nullable=False),
    ).create(bind, checkfirst=True)


def downgrade() -> None:
    op.drop_table("app_config")
    op.drop_table("notice")
