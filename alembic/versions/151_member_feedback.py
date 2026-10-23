"""앱 안 피드백 보상: `member_feedback` 표와 공개 설정 두 행.

왜: 스토어 리뷰에 보상을 거는 것은 Google Play·App Store 정책 위반이다. 대신 스테이지 클리어 뒤
앱 안에서 별점·한 줄 의견을 받고, 처음 낸 회원에게 한 번 무상 크레딧(만료 없음)을 준다
(2026-10-23 대표 지시). 앱은 높은 별점에게만 스토어 공식 리뷰 창을 따로 띄운다 — 보상과 무관하다.

- `member_feedback`: 회원마다 한 줄(별점 1~5, 의견, 플랫폼, 언어, 준 크레딧).
- `promo.feedback.enabled`(true) · `promo.feedback.reward`(30).

운영자가 먼저 넣어 둔 값은 덮지 않는다. 보상만 멈추려면 reward 를 "0", 묻기까지 멈추려면
enabled 를 "false" 로 둔다. downgrade 는 표와 두 행을 지운다.

Revision ID: 151_member_feedback
Revises: 150_character_ko_base_voices
Create Date: 2026-10-23
"""

import sqlalchemy as sa
from alembic import op


revision = "151_member_feedback"
down_revision = "150_character_ko_base_voices"
branch_labels = None
depends_on = None


PUBLIC_KEYS = [
    (
        "promo.feedback.enabled",
        "true",
        "스테이지 클리어 뒤 앱 안 피드백(별점·한 줄 의견)을 묻고 보상한다. false 면 묻지 않는다",
    ),
    (
        "promo.feedback.reward",
        "30",
        "앱 안 피드백을 처음 낸 회원에게 한 번 주는 무상 크레딧. 만료 없음. 0 이면 보상 없이 묻기만 한다",
    ),
]


def upgrade() -> None:
    op.create_table(
        "member_feedback",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column(
            "member_id",
            sa.BigInteger(),
            sa.ForeignKey("member.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("rating", sa.SmallInteger(), nullable=False),
        sa.Column("comment", sa.Text(), nullable=True),
        sa.Column("platform", sa.String(16), nullable=True),
        sa.Column("locale", sa.String(16), nullable=True),
        sa.Column("granted", sa.Integer(), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.UniqueConstraint("member_id", name="uq_member_feedback_member"),
        sa.CheckConstraint("rating BETWEEN 1 AND 5", name="ck_member_feedback_rating"),
    )

    table = sa.table(
        "app_config",
        sa.column("key", sa.String),
        sa.column("value", sa.Text),
        sa.column("is_public", sa.Boolean),
        sa.column("description", sa.Text),
    )
    conn = op.get_bind()
    existing = {row[0] for row in conn.execute(sa.text("SELECT key FROM app_config"))}
    rows = [
        {"key": key, "value": value, "is_public": True, "description": description}
        for key, value, description in PUBLIC_KEYS
        if key not in existing
    ]
    if rows:
        op.bulk_insert(table, rows)


def downgrade() -> None:
    conn = op.get_bind()
    for key, _value, _description in PUBLIC_KEYS:
        conn.execute(sa.text("DELETE FROM app_config WHERE key = :key"), {"key": key})
    op.drop_table("member_feedback")
