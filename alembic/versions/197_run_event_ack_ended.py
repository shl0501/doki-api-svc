"""격리된 run 이벤트 영수증도 chat-svc 에 끝났다고 알릴 수 있게 CHECK 를 넓힌다.

지금까지 `ack_pending` 은 적용된 영수증에만 설 수 있었다. 그래서 이 서비스가 쓸 수 없다고
판정한 이벤트(격리)와 묶일 곳이 사라진 이벤트(탈퇴로 run 기록이 지워진 것 등)는 chat-svc 에
끝났다고 알릴 길이 없어 영원히 다시 왔다(dev 2026-12-02, 미뤄짐 316건·격리 55건).

CHECK 를 넓히기만 하므로 구이미지는 깨지지 않는다 — 구이미지는 격리된 행에 `ack_pending` 을
세우지 않고, ACK 루프도 적용된 행만 고른다.
"""

from alembic import op

revision = "197_run_event_ack_ended"
down_revision = "196_android_only_content_access"
branch_labels = None
depends_on = None

TABLE = "chat_run_event_receipt"


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '500ms'")
    op.execute("SET LOCAL statement_timeout = '10s'")
    op.drop_constraint("ck_run_event_ack_applied", TABLE, type_="check")
    op.create_check_constraint(
        "ck_run_event_ack_ended", TABLE, "NOT ack_pending OR state IN ('applied','quarantined')"
    )


def downgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '500ms'")
    op.execute("SET LOCAL statement_timeout = '10s'")
    # 아직 알리지 못한 격리 행은 대기 표시를 내린다. 구이미지에서는 다시 오는 이벤트로 돌아간다.
    op.execute(f"UPDATE {TABLE} SET ack_pending = false WHERE ack_pending AND state = 'quarantined'")
    op.drop_constraint("ck_run_event_ack_ended", TABLE, type_="check")
    op.create_check_constraint("ck_run_event_ack_applied", TABLE, "NOT ack_pending OR state = 'applied'")
