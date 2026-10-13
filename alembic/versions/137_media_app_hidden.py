"""파일 단위 '앱에서 숨김' 표시(media.app_hidden).

왜: App Store 1.1.4 대응으로 성인 등급(audience_rating)은 갤러리·숏츠·캐릭터·행동에만 걸 수
있었다. 단계 사진·단계 영상·만남 전 이야기 사진에는 걸 자리가 없어, 애매한 사진도 앱에서 뺄
수 없었다(2026-09-28 기록). 등급은 웹에서도 성인인증을 요구하므로 "앱에서만 빼기"에 쓰면 웹
방문자까지 막는다. 그래서 스토어 정책 축을 따로 둔다 — 표시가 붙은 파일은 웹이 아닌 요청의
응답에서 빠지고, 웹에는 그대로 나간다.

되돌리기: 컬럼을 내린다. 앱이 숨김 파일을 다시 받는다.

Revision ID: 137_media_app_hidden
Revises: 136_device_morning_call_alarms
Create Date: 2026-10-13
"""

import sqlalchemy as sa
from alembic import op

revision = "137_media_app_hidden"
down_revision = "136_device_morning_call_alarms"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "media",
        sa.Column("app_hidden", sa.Boolean(), nullable=False, server_default=sa.text("false")),
    )


def downgrade() -> None:
    op.drop_column("media", "app_hidden")
