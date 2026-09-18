"""쇼츠·갤러리에 유료 표시를 단다.

지금까지 유료라는 개념은 채팅 사진(`character_photo.access_tier`)에만 있었다. 쇼츠와
갤러리는 전부 무료라는 전제로 나갔고, 그래서 "이건 유료다"를 앱에 알릴 방법이 없었다.

두 표에 사진과 **같은 어휘**로 컬럼을 더한다.

- `access_tier` : 'free' | 'paid'
- `unlock_cost` : 해금에 드는 크레딧. free 면 NULL

기본값을 'free' 로 두는 것이 핵심이다. 기존 행이 전부 free 가 되므로 **이 마이그레이션
만으로는 아무것도 잠기지 않는다.** 컬럼이 생겼다고 이미 올라간 쇼츠가 잠기면 안 된다.

여기까지는 표시까지다. 실제 해금(크레딧 차감 + 누가 무엇을 풀었는지)은 사진의
`member_photo_unlock` 에 해당하는 표가 있어야 하고, 그 표는 아직 없다. 그래서 서버는
paid 여도 URL 을 그대로 내려주고, 가림은 클라이언트가 한다 — 서버가 먼저 URL 을
숨기면 값을 치른 사람도 다시 잠긴다.

되돌리기: `alembic downgrade 079_video_chatting_status_check`. 컬럼이 사라지고 어떤 게시물을
유료로 표시했는지는 잃는다(무료로 돌아간다). 결제 원장은 건드리지 않는다 — 애초에
이 컬럼으로 돈이 오가지 않는다.
"""

import sqlalchemy as sa
from alembic import op

# 이미 로컬 DB에 적용된 revision이라 이름은 그대로 둔다. 최신 main과의 합류는
# `080_merge_paid_content_heads`가 담당한다.
revision = "056_paid_content_flag"
down_revision = "069_shorts_sort_order"
branch_labels = None
depends_on = None

_TABLES = ("shorts", "gallery")


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    for table in _TABLES:
        existing = {c["name"] for c in inspector.get_columns(table)}
        if "access_tier" not in existing:
            op.add_column(
                table,
                sa.Column(
                    "access_tier",
                    sa.String(length=20),
                    nullable=False,
                    server_default="free",
                ),
            )
        if "unlock_cost" not in existing:
            op.add_column(table, sa.Column("unlock_cost", sa.Integer(), nullable=True))


def downgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    for table in _TABLES:
        existing = {c["name"] for c in inspector.get_columns(table)}
        if "unlock_cost" in existing:
            op.drop_column(table, "unlock_cost")
        if "access_tier" in existing:
            op.drop_column(table, "access_tier")
