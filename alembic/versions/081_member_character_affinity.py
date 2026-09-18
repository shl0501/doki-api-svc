"""080 이 지운 4축 자리에 챕터 단위 공략도 원장을 세운다.

`080_retire_relationship_axes` 가 `member_character` 의 4축(`affinity_familiarity`·
`trust`·`comfort`·`attraction`)과 `affinity_updated_at` 을 지웠다. 그 뒤로 이 표에는
점수를 담을 자리가 하나도 없었다 — 판 하나 안에서만 사는 chat-svc 의 판정값과 달리,
회원×캐릭터 누적 공략도의 정본은 여기 있어야 한다(ADR-0020).

`affinity_score` 는 **이번 챕터**에서 모은 점수다. 새 챕터 세션과 리트라이마다 0 으로
되돌린다. `affinity_offset` 은 지금까지 통과한 챕터들의 목표 합이라 챕터를 넘어
이어지고, 앱이 보는 게이지는 둘의 합이다. `affinity_stage_targets` 는 통과한 챕터의
목표(`{stage_uid: target}`)를 남겨 offset 을 다시 계산할 수 있게 하는 근거이지 정본은
아니다. `affinity_last_turn` 은 원장에 마지막으로 반영한 turnNo 다(단조 증가 가드).
`affinity_run_id` 는 score·last_turn 이 속한 run 이라, 값이 바뀌면 score 를 0 에서
다시 센다.

score·offset 의 server_default 는 떼지 않는다. 027 이 4축을 만들 때처럼 기존 행을
채우고 떼는 임시 default 가 아니라, 앞으로도 0 에서 시작하는 것이 맞는 값이고
default 가 있으면 INSERT 에서 값을 빠뜨려도 안전하다.

downgrade 는 컬럼의 모양만 되돌린다. 080 과 마찬가지로 값은 복원하지 않는다 — 원장이
사라지면 그 챕터의 점수를 되살릴 근거가 없다.

Revision ID: 081_member_character_affinity
Revises: 080_retire_relationship_axes
Create Date: 2026-09-18
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "081_member_character_affinity"
down_revision = "080_retire_relationship_axes"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "member_character",
        sa.Column(
            "affinity_score",
            sa.SmallInteger(),
            nullable=False,
            server_default="0",
        ),
    )
    op.add_column(
        "member_character",
        sa.Column(
            "affinity_offset",
            sa.SmallInteger(),
            nullable=False,
            server_default="0",
        ),
    )
    op.add_column(
        "member_character",
        sa.Column(
            "affinity_stage_targets",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=True,
        ),
    )
    op.add_column(
        "member_character",
        sa.Column("affinity_last_turn", sa.Integer(), nullable=True),
    )
    op.add_column(
        "member_character",
        sa.Column("affinity_run_id", sa.String(64), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("member_character", "affinity_run_id")
    op.drop_column("member_character", "affinity_last_turn")
    op.drop_column("member_character", "affinity_stage_targets")
    op.drop_column("member_character", "affinity_offset")
    op.drop_column("member_character", "affinity_score")
