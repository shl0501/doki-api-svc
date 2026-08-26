"""푸시 토큰 저장을 실제로 쓸 수 있게 만든다.

`member_device` 는 표만 있고 아무도 쓰지 않았다. 앱이 켜질 때마다 토큰을 보내는
구조라 그대로 두면 같은 토큰이 계속 쌓이고, 죽은 토큰을 골라낼 기준도 없다.

- `fcm_token` 유니크: 기기 하나 = 행 하나. 재로그인으로 주인이 바뀌면 그 행의
  주인만 바뀐다(토큰은 기기에 붙지 회원에 붙지 않는다).
- `last_seen_at`: 앱이 살아 있다고 알려 온 마지막 시각. 오래된 토큰 정리 기준.
- `created_at`: 언제부터 있던 기기인지.

Revision ID: 028_push_token
Revises: 027_affinity
"""

from alembic import op
import sqlalchemy as sa

revision = "028_push_token"
down_revision = "027_affinity"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "member_device",
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
    )
    op.add_column(
        "member_device",
        sa.Column(
            "last_seen_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
    )
    # 유니크를 걸기 전에 중복·빈 토큰을 정리한다. 지금은 0행이지만 멱등하게 둔다.
    op.execute("delete from member_device where fcm_token is null")
    op.execute(
        "delete from member_device a using member_device b"
        " where a.fcm_token = b.fcm_token and a.id < b.id"
    )
    op.alter_column("member_device", "fcm_token", nullable=False)
    op.create_unique_constraint("uq_member_device_fcm_token", "member_device", ["fcm_token"])


def downgrade() -> None:
    op.drop_constraint("uq_member_device_fcm_token", "member_device", type_="unique")
    op.alter_column("member_device", "fcm_token", nullable=True)
    op.drop_column("member_device", "last_seen_at")
    op.drop_column("member_device", "created_at")
