"""gallery_like 유니크 제약 — 중복 좋아요 방지

Revision ID: 011_gallery_like_unique
Revises: 010_auth_persistence
Create Date: 2026-07-08
"""

from typing import Sequence, Union

from alembic import op

revision: str = "011_gallery_like_unique"
down_revision: Union[str, None] = "010_auth_persistence"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # 중복 (member_id, gallery_id) 정리 (제약 추가 전 선행). gallery_like는 자식 FK가 없어 blind dedupe 안전.
    op.execute(
        "DELETE FROM gallery_like a USING gallery_like b "
        "WHERE a.id > b.id AND a.member_id = b.member_id AND a.gallery_id = b.gallery_id"
    )
    op.create_unique_constraint(
        "uq_gallery_like_member_gallery", "gallery_like", ["member_id", "gallery_id"]
    )


def downgrade() -> None:
    op.drop_constraint("uq_gallery_like_member_gallery", "gallery_like", type_="unique")
