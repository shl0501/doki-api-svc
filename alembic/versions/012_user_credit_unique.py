"""user_credit 유니크 — 회원당 지갑 1개

Revision ID: 012_user_credit_unique
Revises: 011_gallery_like_unique
Create Date: 2026-07-08

주의: 010·011과 달리 여기서는 blind dedupe를 하지 않는다. user_credit은 credit_lot·
credit_history가 참조하므로 중복 지갑을 단순 삭제하면 자식 행이 orphan되거나 크레딧
잔액이 소실된다. 신규 배포 시 user_credit은 쓰기 경로가 없어 비어 있으므로 이 제약은
안전하게 적용된다. 만약 운영 DB에 동일 user_id 지갑이 여럿이면, 잔액 합산 + credit_lot·
credit_history 재지정을 수동으로 선행한 뒤 이 마이그레이션을 적용해야 한다.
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
