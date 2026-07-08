"""인증 영속화 — member.email, member_social_auth 유니크

Revision ID: 010_auth_persistence
Revises: 009_erd_v2
Create Date: 2026-07-08

"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "010_auth_persistence"
down_revision: Union[str, None] = "009_erd_v2"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("member", sa.Column("email", sa.String(255), nullable=True))
    # 중복 (social_type, social_account) 정리 (제약 추가 전 선행 — 없으면 populated DB에서 실패).
    # member_social_auth는 자식 FK가 없어 blind dedupe가 안전하다(min id 보존).
    op.execute(
        "DELETE FROM member_social_auth a USING member_social_auth b "
        "WHERE a.id > b.id AND a.social_type = b.social_type "
        "AND a.social_account = b.social_account"
    )
    op.create_unique_constraint(
        "uq_social_auth_type_account",
        "member_social_auth",
        ["social_type", "social_account"],
    )


def downgrade() -> None:
    op.drop_constraint("uq_social_auth_type_account", "member_social_auth", type_="unique")
    op.drop_column("member", "email")
