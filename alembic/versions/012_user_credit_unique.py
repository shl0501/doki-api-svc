"""user_credit 유니크 — 회원당 지갑 1개

Revision ID: 012_user_credit_unique
Revises: 011_gallery_like_unique
Create Date: 2026-07-08
"""

from typing import Sequence, Union

from alembic import op

revision: str = "012_user_credit_unique"
down_revision: Union[str, None] = "011_gallery_like_unique"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_unique_constraint("uq_user_credit_user", "user_credit", ["user_id"])


def downgrade() -> None:
    op.drop_constraint("uq_user_credit_user", "user_credit", type_="unique")
