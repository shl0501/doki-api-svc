"""강하린 2단계 목표를 경기장 안(야간 경기가 끝난 관중석)으로 바꾼다.

사용자 결정(2026-10-06): 치어리더 복장·장소의 특수성을 살린 사진·영상을 쓰려고, 이야기가
경기장을 벗어나지 않게 한다. 2단계는 "연습 끝난 밤 편의점 벤치"에서 "야간 경기가 끝난 밤,
텅 빈 관중석"으로 바뀐다(사용자가 준 2단계 사진: 밤 관중석, 응원복 위 흰 셔츠). 만남 전 이야기 본문은 묶음 파일
(`data/approved_stage_stories.json`)이 배포 잡으로 바꾼다 — 여기서는 단계 목표만 맞춘다.

강하린이 없는 환경(빈 DB)에서는 아무것도 하지 않는다.

Revision ID: 117_harin_stage2_stadium
Revises: 116_register_kang_harin
"""
from alembic import op
import sqlalchemy as sa

revision = "117_harin_stage2_stadium"
down_revision = "116_register_kang_harin"
branch_labels = None
depends_on = None

STAGE_UID = "3ad85a55-6810-5563-b05f-4db84af453b4"
GOAL = "야간 경기가 끝난 밤 텅 빈 관중석에 나란히 앉아, 응원 뒤의 피로와 진짜 하고 싶은 일을 나누며 서로를 더 알아 간다"
OLD_GOAL = "연습이 끝난 늦은 밤, 응원 뒤의 피로와 진짜 하고 싶은 일을 나누며 서로를 더 알아 간다"


def upgrade() -> None:
    op.get_bind().execute(
        sa.text("UPDATE character_stage SET goal = :goal WHERE stage_uid = :uid"),
        {"goal": GOAL, "uid": STAGE_UID},
    )


def downgrade() -> None:
    op.get_bind().execute(
        sa.text("UPDATE character_stage SET goal = :goal WHERE stage_uid = :uid"),
        {"goal": OLD_GOAL, "uid": STAGE_UID},
    )
