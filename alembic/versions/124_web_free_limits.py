"""웹 무료 규칙의 하루 상한과, 0 크레딧 특별행동 소장 행을 허락하는 스키마.

왜: 웹(`X-Client-Platform: web`)은 채팅 사진과 private 가 아닌 특별행동을 크레딧 없이 연다
(`services.web_free`). 무료라도 해금·소장 행은 남긴다 — 다음 접속에도 열려 있어야 하고, 회원별
하루 상한이 그 행을 센다. 셋을 한다.

1. 하루 상한 세 행(`is_public` true — 웹이 남은 수를 그린다). 운영자가 먼저 넣은 행은 덮지 않는다.

   - `web.daily_free_photo_unlocks` = 30
   - `web.daily_free_special_clips` = 30
   - `web.daily_call_replies` = 100

2. `member_special_clip_entitlement` 가 가격 0·원장 없는 행을 받게 한다. 사진 해금
   (`member_photo_unlock`)은 처음부터 `credit_history_id`·`spent_credit` 이 비어도 되는 모양이라
   손대지 않는다.

   - `credit_history_id` NOT NULL → NULL 허용. 돈이 움직이지 않았으니 가리킬 거래가 없다.
     0 원짜리 `credit_history` 를 지어 넣는 쪽도 봤지만, 결제 내역(MY → 결제 내역)에 "0 크레딧
     사용" 줄이 하루 수십 개 쌓이고 원장 합계 검증이 0 원 거래를 따로 걸러야 해서 버렸다.
     UNIQUE 는 그대로다 — NULL 은 서로 겹치지 않는다.
   - `ck_special_clip_entitlement_price`: `credit_price > 0` → `>= 0`. 차감 합계 제약
     (`spent_paid + spent_free = credit_price`)은 그대로 맞는다(0 = 0 + 0).

3. `chat_stream_turn (member_id, created_at)` 인덱스. 통화 답장 상한이 턴마다 "이 회원의 오늘
   턴"을 센다. 있던 (member_id, character_id, created_at) 인덱스는 캐릭터를 건너뛰는 이 조회에
   맞지 않는다.

되돌리기: 무료 소장 행(`credit_history_id IS NULL`)을 **지우고** 제약을 되돌린다 — 옛 제약은
그 행을 받을 수 없다. 지운 행은 웹 회원이 무료로 연 특별행동이고, 되돌린 코드에서는 어차피
유료로 다시 사야 한다.

Revision ID: 124_web_free_limits
Revises: 123_overseas_package_prices
Create Date: 2026-10-07
"""

import sqlalchemy as sa
from alembic import op


revision = "124_web_free_limits"
down_revision = "123_overseas_package_prices"
branch_labels = None
depends_on = None


TABLE = "member_special_clip_entitlement"
PRICE_CHECK = "ck_special_clip_entitlement_price"
TURN_INDEX = "ix_chat_stream_turn_member_created"

LIMITS = (
    (
        "web.daily_free_photo_unlocks",
        "30",
        "웹에서 회원이 하루(KST)에 크레딧 없이 풀 수 있는 채팅 사진 수. 0 이면 무료 해금을 막는다",
    ),
    (
        "web.daily_free_special_clips",
        "30",
        "웹에서 회원이 하루(KST)에 크레딧 없이 열 수 있는 특별행동(private 제외) 수",
    ),
    (
        "web.daily_call_replies",
        "100",
        "웹에서 회원이 하루(KST)에 통화 중 받을 수 있는 AI 답장 수. 오프닝은 세지 않는다",
    ),
)


def upgrade() -> None:
    bind = op.get_bind()
    for key, value, description in LIMITS:
        bind.execute(
            sa.text(
                "INSERT INTO app_config (key, value, is_public, description) "
                "VALUES (:key, :value, true, :description) "
                "ON CONFLICT (key) DO NOTHING"
            ),
            {"key": key, "value": value, "description": description},
        )

    op.alter_column(TABLE, "credit_history_id", existing_type=sa.BigInteger(), nullable=True)
    op.drop_constraint(PRICE_CHECK, TABLE, type_="check")
    op.create_check_constraint(PRICE_CHECK, TABLE, "credit_price >= 0")

    op.create_index(TURN_INDEX, "chat_stream_turn", ["member_id", "created_at"])


def downgrade() -> None:
    op.drop_index(TURN_INDEX, table_name="chat_stream_turn")

    op.execute(f"DELETE FROM {TABLE} WHERE credit_history_id IS NULL")
    op.drop_constraint(PRICE_CHECK, TABLE, type_="check")
    op.create_check_constraint(PRICE_CHECK, TABLE, "credit_price > 0")
    op.alter_column(TABLE, "credit_history_id", existing_type=sa.BigInteger(), nullable=False)

    op.get_bind().execute(
        sa.text("DELETE FROM app_config WHERE key IN :keys").bindparams(
            sa.bindparam("keys", expanding=True)
        ),
        {"keys": [key for key, _, _ in LIMITS]},
    )
