"""회원 무리별 콘텐츠 노출 설정 행을 더한다(`content.segments`).

왜: 2026-11-08 — 캐릭터·쇼츠를 관리자(미리보기 회원)에게만, 또는 특정 시각 이후 가입한 신규
회원에게만 보이게 하거나 신규에게서 감추고 싶다. 배포 없이 백오피스에서 고치도록 정책 값 하나로
둔다(ADR-0026). 표와 컬럼은 바꾸지 않는다 — 가입 시각은 `member.created_at` 을 쓴다.

빈 객체 `{}` 로 넣는다. 아무것도 가르지 않으므로 이 마이그레이션만으로 보이는 것은 바뀌지 않는다.
운영자가 먼저 넣어 둔 값은 덮지 않는다.

Revision ID: 193_content_segments
Revises: 192_ui_copy_yue_gaps
Create Date: 2026-11-08
"""

import sqlalchemy as sa
from alembic import op


revision = "193_content_segments"
down_revision = "192_ui_copy_yue_gaps"
branch_labels = None
depends_on = None

KEY = "content.segments"
VALUE = "{}"
DESCRIPTION = (
    '회원 무리별 노출(JSON). {"preview_member_ids": [회원 id], "new_member_since": "ISO 시각+시간대", '
    '"characters": {"<id>": "preview|new|existing"}, "shorts": {"<id>": "preview|new|existing"}}. '
    '목록·탐색·검색·피드에서만 뺀다. {} 이면 모두에게 보인다'
)


def upgrade() -> None:
    bind = op.get_bind()
    exists = bind.execute(
        sa.text("SELECT 1 FROM app_config WHERE key = :key"), {"key": KEY}
    ).scalar()
    if exists is None:
        table = sa.table(
            "app_config",
            sa.column("key", sa.String),
            sa.column("value", sa.Text),
            sa.column("is_public", sa.Boolean),
            sa.column("description", sa.Text),
        )
        op.bulk_insert(
            table,
            [{"key": KEY, "value": VALUE, "is_public": False, "description": DESCRIPTION}],
        )


# 행 하나만 지운다. 운영자가 고친 값은 함께 사라진다.
def downgrade() -> None:
    op.execute(sa.text("DELETE FROM app_config WHERE key = :key").bindparams(key=KEY))
