"""취소된 결제에 사유와 강제 취소자를 남긴다.

지금까지 취소는 **본인 것만, 적립된 크레딧이 그대로 남아 있을 때만** 됐다. 그 가드는
"300개를 사서 다 쓰고 환불받는" 길을 막으려고 있는 것이라 옳지만, 그 바깥의 일이
실제로 생긴다 — 웹훅이 유실돼 크레딧이 안 들어간 결제, 고객센터로 들어온 환불 요구,
카드사 이의제기. 지금은 그런 상황에서 DB 를 직접 만지는 수밖에 없고, 그러면 **아무
기록도 남지 않는다.**

관리자 강제 취소 창구를 열면서 두 칸을 더한다.

    cancel_reason   왜 취소했나. 본인 취소도 함께 남긴다
    cancelled_by    누가 강제했나. **본인 취소는 NULL** 이다

`cancelled_by` 가 NULL 인지 아닌지가 "평소 가드를 통과한 취소"와 "가드를 넘긴 취소"를
가른다. 분쟁에서 먼저 보는 자리다.

둘 다 nullable 이다. 이미 취소된 옛 결제는 사유를 알 길이 없으므로 비워 둔다 —
없는 값을 지어내 채우지 않는다.

되돌리기: `alembic downgrade 056_paid_content_flag` 로 두 칸이 사라진다. 그동안 쌓인
취소 사유와 강제 취소자 기록은 잃는다.

**주의:** `down_revision` 이 `056_paid_content_flag` 인 것은 그것이 지금 head 이기
때문이다(파일 이름은 056 이지만 069 뒤에 붙어 있다). 그 마이그레이션은 다른 세션의
작업이라 번호가 바뀔 수 있고, 그러면 아래 한 줄을 따라 고쳐야 한다.
"""

import sqlalchemy as sa
from alembic import op

revision = "070_payment_cancel_audit"
down_revision = "056_paid_content_flag"
branch_labels = None
depends_on = None

#: 컬럼 객체가 아니라 (이름, 타입) 으로 들고 있다가 그때그때 만든다. `sa.Column` 은
#: 한 번 표에 붙으면 재사용할 수 없어, 모듈 수준에 두면 두 번째 실행에서 터진다.
_COLUMNS = (
    ("cancel_reason", sa.String(length=255)),
    ("cancelled_by", sa.String(length=100)),
)


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    existing = {c["name"] for c in inspector.get_columns("payment")}
    for name, type_ in _COLUMNS:
        if name not in existing:
            op.add_column("payment", sa.Column(name, type_, nullable=True))


def downgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    existing = {c["name"] for c in inspector.get_columns("payment")}
    for name in ("cancelled_by", "cancel_reason"):
        if name in existing:
            op.drop_column("payment", name)
