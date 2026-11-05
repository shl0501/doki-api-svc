"""오퍼월(무료 충전소) 포스트백 지급 표와 꺼진 공급자 설정을 더한다(확장 단계).

왜: 2026-11-06 — 외부 오퍼월(핀크럭스·TNK·애드팝콘 등)에서 미션을 마친 회원에게 네트워크의
서버 간 포스트백으로 무상 크레딧을 준다. 네트워크와는 아직 계약 전이라 배포 없이 설정으로 켜도록
공급자 설정을 정책 값(`offerwall.providers`)으로 두고 빈 객체(모두 꺼짐)로 넣는다(ADR-0026).
서명 시크릿은 표에 넣지 않는다 — 환경 설정 `OFFERWALL_SECRET_<키 대문자>`.

- `offerwall_reward`: 새 빈 표. `(provider, transaction_id)` 유일 제약이 같은 거래의 두 번째 지급을
  막는다. 옛 이미지는 읽지 않는다.
- `app_config` 행 하나. 운영자가 먼저 넣어 둔 값은 덮지 않는다.

Revision ID: 183_offerwall_reward
Revises: 182_unprocessed_callback
Create Date: 2026-11-06
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql


revision = "183_offerwall_reward"
down_revision = "182_unprocessed_callback"
branch_labels = None
depends_on = None

KEY = "offerwall.providers"
VALUE = "{}"
DESCRIPTION = (
    '오퍼월 공급자별 포스트백 설정(JSON). {"<키>": {"enabled", "title", "launch_url", '
    '"user_param", "txn_param", "reward_param", "sign_param", "sign_fields", "sign_algo", '
    '"allowed_ips", "max_reward", "ok_body", "dup_body"}}. {} 이면 모두 꺼짐. docs/offerwall.md'
)


def upgrade() -> None:
    op.create_table(
        "offerwall_reward",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column("provider", sa.String(32), nullable=False),
        sa.Column("transaction_id", sa.String(255), nullable=False),
        sa.Column(
            "member_id",
            sa.BigInteger(),
            sa.ForeignKey("member.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("credits", sa.Integer(), nullable=False),
        sa.Column("payload", postgresql.JSONB(), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.UniqueConstraint(
            "provider", "transaction_id", name="uq_offerwall_reward_provider_txn"
        ),
    )
    op.create_index("ix_offerwall_reward_member_id", "offerwall_reward", ["member_id"])

    bind = op.get_bind()
    exists = bind.execute(
        sa.text("SELECT 1 FROM app_config WHERE key = :key"), {"key": KEY}
    ).scalar()
    if exists is None:
        table = sa.table(
            "app_config",
            sa.column("key", sa.String),
            sa.column("value", sa.Text),
            sa.column("is_public", sa.Boolean),
            sa.column("description", sa.Text),
        )
        op.bulk_insert(
            table,
            [{"key": KEY, "value": VALUE, "is_public": False, "description": DESCRIPTION}],
        )


# contract-step: 되돌리기는 롤링 창 밖이다. 새 표와 새 행만 지운다. 지급 원장(credit_history)은 남는다.
def downgrade() -> None:
    op.execute(sa.text("DELETE FROM app_config WHERE key = :key").bindparams(key=KEY))
    op.drop_index("ix_offerwall_reward_member_id", table_name="offerwall_reward")
    op.drop_table("offerwall_reward")
