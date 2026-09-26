"""쇼츠·게시글에 항목 단위 이용 등급을 둔다.

캐릭터 단위 `character.audience_rating` 만으로는 "전체 이용가 캐릭터의 성인용 몇 편"
(이서연·이하은의 침대·탈의 컷)을 못 가린다. App Store 재심사(1.1.4) 대응으로 성인
콘텐츠를 웹 전용으로 돌리면서, 그 몇 편을 항목 단위로 거르기 위한 컬럼이다.

기본 'ALL' 이라 기존 행은 전부 그대로 공개다 — 컬럼이 생겼다고 잠기는 편은 없다.
실제 ADULT 지정은 scripts/set_audience_flags.py(배포 잡 audience-flags)가 한다.

Revision ID: 098_item_audience_rating
Revises: 097_special_clip_entitlement
Create Date: 2026-09-26
"""

from alembic import op
import sqlalchemy as sa


revision = "098_item_audience_rating"
down_revision = "097_special_clip_entitlement"
branch_labels = None
depends_on = None


def upgrade() -> None:
    for table in ("shorts", "gallery"):
        op.add_column(
            table,
            sa.Column(
                "audience_rating",
                sa.String(length=10),
                nullable=False,
                server_default="ALL",
            ),
        )
        op.create_check_constraint(
            f"ck_{table}_audience_rating",
            table,
            "audience_rating IN ('ALL','ADULT')",
        )


def downgrade() -> None:
    for table in ("shorts", "gallery"):
        op.drop_constraint(f"ck_{table}_audience_rating", table, type_="check")
        op.drop_column(table, "audience_rating")
