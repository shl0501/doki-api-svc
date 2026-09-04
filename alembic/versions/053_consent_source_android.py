"""동의 출처에 android 를 더한다.

동의 기록은 '언제·어디서 동의했는가'가 증빙이라, 안드로이드에서 받은 동의를 web 으로
적어 둘 수 없다. 그런데 스키마와 DB 제약이 ios/web 둘만 허용해서, 안드로이드 앱은
마케팅 수신 동의를 저장할 방법이 아예 없었다.

제약만 바꾼다. 기존 행은 값이 그대로라 손대지 않는다.
"""

from alembic import op

revision = "053_consent_source_android"
down_revision = "052_nicepay_payment"
branch_labels = None
depends_on = None

_TABLES = {
    "member_consent": ("ck_member_consent_source", "last_source"),
    "member_consent_history": ("ck_member_consent_history_source", "source"),
}


def upgrade() -> None:
    for table, (constraint, column) in _TABLES.items():
        op.drop_constraint(constraint, table, type_="check")
        op.create_check_constraint(
            constraint, table, f"{column} IN ('ios', 'android', 'web')"
        )


def downgrade() -> None:
    # 되돌리기 전에 android 로 남은 기록을 web 으로 바꾸지 않는다 — 증빙을 고쳐 쓰는 셈이다.
    # 그런 행이 있으면 제약을 다시 걸 때 실패하고, 그게 맞는 동작이다.
    for table, (constraint, column) in _TABLES.items():
        op.drop_constraint(constraint, table, type_="check")
        op.create_check_constraint(constraint, table, f"{column} IN ('ios', 'web')")
