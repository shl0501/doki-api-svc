"""통화 가능 여부를 캐릭터마다 켜고 끈다.

영상 세트가 없거나(정다은) 대화 콘텐츠가 없어 관계가 오르지 않는(유이) 캐릭터가
있다. 겉보기엔 통화가 되니 사용자는 아무리 잘해 줘도 단계가 안 오르는 이유를
알 수 없다. 준비가 안 된 캐릭터는 통화 버튼 자체를 막는다.

자동 판정이 아니라 컬럼으로 둔 이유는, "영상이 있다"와 "내보낼 준비가 됐다"가
다르기 때문이다 — 유이는 1단계 세트가 온전한데도 막아야 한다.

Revision ID: 029_call_enabled
Revises: 028_push_token
"""

from alembic import op
import sqlalchemy as sa

revision = "029_call_enabled"
down_revision = "028_push_token"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "character",
        sa.Column(
            "call_enabled", sa.Boolean(), nullable=False, server_default=sa.true()
        ),
    )


def downgrade() -> None:
    op.drop_column("character", "call_enabled")
