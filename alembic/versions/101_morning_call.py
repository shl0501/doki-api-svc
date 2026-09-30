"""모닝콜 반복 예약과 회차 원장을 추가한다."""

import sqlalchemy as sa

from alembic import op

revision = "101_morning_call"
down_revision = "100_preregister_offer"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "morning_call_schedule",
        sa.Column("id", sa.BigInteger(), primary_key=True),
        sa.Column(
            "member_id",
            sa.BigInteger(),
            sa.ForeignKey("member.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "character_id",
            sa.BigInteger(),
            sa.ForeignKey("character.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("minute_of_day", sa.Integer(), nullable=False),
        sa.Column("timezone", sa.String(64), nullable=False),
        sa.Column("weekdays_mask", sa.Integer(), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("next_fire_at", sa.DateTime(timezone=True)),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.UniqueConstraint(
            "member_id", "character_id", name="uq_morning_call_schedule_pair"
        ),
        sa.CheckConstraint(
            "minute_of_day BETWEEN 0 AND 1439", name="ck_morning_call_time"
        ),
        sa.CheckConstraint(
            "weekdays_mask BETWEEN 1 AND 127", name="ck_morning_call_weekdays"
        ),
        sa.CheckConstraint("revision > 0", name="ck_morning_call_revision"),
        sa.CheckConstraint(
            "NOT enabled OR next_fire_at IS NOT NULL", name="ck_morning_call_next"
        ),
    )
    op.create_index(
        "ix_morning_call_due",
        "morning_call_schedule",
        ["next_fire_at", "id"],
        postgresql_where=sa.text("enabled"),
    )
    op.create_table(
        "morning_call_occurrence",
        sa.Column("id", sa.BigInteger(), primary_key=True),
        sa.Column(
            "schedule_id",
            sa.BigInteger(),
            sa.ForeignKey("morning_call_schedule.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("schedule_revision", sa.Integer(), nullable=False),
        sa.Column("scheduled_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column(
            "call_id",
            sa.BigInteger(),
            sa.ForeignKey("video_chatting.id", ondelete="SET NULL"),
        ),
        sa.Column("accepted_at", sa.DateTime(timezone=True)),
        sa.Column("received_at", sa.DateTime(timezone=True)),
        sa.Column("resumed", sa.Boolean(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.UniqueConstraint(
            "schedule_id", "scheduled_at", name="uq_morning_call_occurrence"
        ),
        sa.CheckConstraint(
            "status IN ('pending','accepted','declined','cancelled','expired','no_devices')",
            name="ck_morning_call_occurrence_status",
        ),
        sa.CheckConstraint(
            "expires_at > scheduled_at", name="ck_morning_call_expiration"
        ),
    )
    op.create_index(
        "ix_morning_call_occurrence_schedule_id",
        "morning_call_occurrence",
        ["schedule_id"],
    )
    op.create_index(
        "ix_morning_call_expiry",
        "morning_call_occurrence",
        ["status", "expires_at", "id"],
    )
    op.create_index(
        "ix_outbox_event_type_due",
        "outbox_event",
        ["event_type", "status", "available_at", "id"],
    )
    op.create_index(
        "ix_outbox_event_type_lease",
        "outbox_event",
        ["event_type", "status", "locked_until", "id"],
    )


def downgrade():
    bind = op.get_bind()
    if (
        bind.execute(sa.text("SELECT 1 FROM morning_call_schedule LIMIT 1")).first()
        or bind.execute(
            sa.text(
                "SELECT 1 FROM outbox_event WHERE event_type = 'morning_call.push' LIMIT 1"
            )
        ).first()
    ):
        raise RuntimeError(
            "refusing morning call downgrade: reservations or delivery history exist"
        )
    op.drop_index("ix_outbox_event_type_lease", table_name="outbox_event")
    op.drop_index("ix_outbox_event_type_due", table_name="outbox_event")
    op.drop_table("morning_call_occurrence")
    op.drop_table("morning_call_schedule")
