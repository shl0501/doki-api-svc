"""사전신청 창을 연다 — promo.preregister.enabled 를 true 로 한 번 바꾼다.

100 은 스위치를 꺼 둔 채로 배포했다. 켜는 길이 RDS 행 직접 수정뿐인데 그
접근이 없어서, 한 번만 도는 마이그레이션으로 켠다. 배포 잡으로 만들지 않은
이유: 잡은 매 배포마다 다시 돌아 운영자가 DB 에서 끈 값을 되살린다.

이후 끄고 켜는 것은 여전히 app_config 행을 고치는 것이다. 이 리비전은 다시
돌지 않는다.
"""

from alembic import op

revision = "102_enable_preregister_offer"
down_revision = "101_morning_call"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "UPDATE app_config SET value = 'true' WHERE key = 'promo.preregister.enabled'"
    )


def downgrade() -> None:
    op.execute(
        "UPDATE app_config SET value = 'false' WHERE key = 'promo.preregister.enabled'"
    )
