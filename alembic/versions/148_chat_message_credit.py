"""채팅방 메시지 한 개에 크레딧을 받는다(2026-10-21 대표 지시).

왜: 여자친구가 되면 열리는 채팅방(통화 밖 글 채팅)에서 사용자가 보내는 메시지마다 10 크레딧을
받는다. 통화 안의 턴은 분 과금(147)이 이미 받으므로 여기 들지 않는다.

- `price.chat_message_cost`(공개, "10"): 메시지 한 개의 가격. 0 이면 받지 않는다. 앱이 입력창
  옆에 "메시지 1개 N크레딧" 을 그리는 값이기도 하다.

운영자가 먼저 넣어 둔 값은 덮지 않는다.

되돌리기: downgrade 는 이 행 하나를 지운다. 과금만 멈추려면 값을 "0" 으로 둔다(돈이 움직이는
자리는 트랜잭션에서 바로 읽는다).

Revision ID: 148_chat_message_credit
Revises: 147_call_credit_billing
Create Date: 2026-10-21
"""

import sqlalchemy as sa
from alembic import op


revision = "148_chat_message_credit"
down_revision = "147_call_credit_billing"
branch_labels = None
depends_on = None


# (key, value, description) — 공개. 설명은 app/services/app_settings.py 선언과 같다.
PUBLIC_KEYS = [
    (
        "price.chat_message_cost",
        "10",
        "채팅방(통화 밖 글 채팅)에서 보내는 메시지 한 개의 크레딧 가격. 0 이면 받지 않는다",
    ),
]


def upgrade() -> None:
    table = sa.table(
        "app_config",
        sa.column("key", sa.String),
        sa.column("value", sa.Text),
        sa.column("is_public", sa.Boolean),
        sa.column("description", sa.Text),
    )
    conn = op.get_bind()
    existing = {row[0] for row in conn.execute(sa.text("SELECT key FROM app_config"))}
    rows = [
        {"key": key, "value": value, "is_public": True, "description": description}
        for key, value, description in PUBLIC_KEYS
        if key not in existing
    ]
    if rows:
        op.bulk_insert(table, rows)


def downgrade() -> None:
    conn = op.get_bind()
    for key, _value, _description in PUBLIC_KEYS:
        conn.execute(sa.text("DELETE FROM app_config WHERE key = :key"), {"key": key})
