"""통화 중 캐릭터가 사용자 행동을 보고 먼저 건네는 한마디(aside)의 횟수·간격과 설정.

왜: 사용자가 말없이 손가락 하트·손 흔들기 같은 행동을 하면 캐릭터가 먼저 알아채고 짧게
반응한다(`services.conversation.call_aside`). 턴을 쓰지 않는 생성이라 남발되면 귀찮고 비용이
든다. 그래서 통화 행에 수와 마지막 시각만 둔다. 무엇을 보고 무슨 말을 했는지는 남기지 않는다
— 관찰은 어디에도 저장하지 않는다는 원칙 그대로다. 다음 턴에 그 말을 기억시키는 일은 서명한
토큰을 앱이 다음 발화에 실어 오는 것으로 한다.

1. `video_chatting.aside_count`(기본 0), `video_chatting.aside_last_at`.
2. 설정 다섯 행(`is_public` true — 앱이 읽는다). 운영자가 먼저 넣은 행은 덮지 않는다.

   - `call.reaction.enabled` = true
   - `call.reaction.keys` = 손가락 하트·두 손 하트·손 흔들기·윙크·V·엄지 척
   - `call.reaction.min_interval_seconds` = 30
   - `call.reaction.stage_max` = 2 (턴 제한 있는 스테이지만. 여자친구 통화는 세지 않는다)
   - `call.reaction.quiet_seconds` = 2

Revision ID: 140_call_aside
Revises: 139_register_jung_daon
Create Date: 2026-10-14
"""

import sqlalchemy as sa
from alembic import op


revision = "140_call_aside"
down_revision = "139_register_jung_daon"
branch_labels = None
depends_on = None


SETTINGS = (
    (
        "call.reaction.enabled",
        "true",
        "통화 중 사용자 행동을 보고 캐릭터가 먼저 한마디 건네는 기능을 켠다",
    ),
    (
        "call.reaction.keys",
        "hand.finger_heart,hands.heart,hand.wave,eyes.wink,hand.v_sign,hand.thumbs_up",
        "캐릭터가 먼저 반응하는 행동(관찰 키, 쉼표 구분). 대화 중 저절로 나오는 표정은 넣지 않는다",
    ),
    (
        "call.reaction.min_interval_seconds",
        "30",
        "먼저 건넨 한마디 사이 최소 간격(초). 여자친구·스테이지 공통",
    ),
    (
        "call.reaction.stage_max",
        "2",
        "턴 제한이 있는 스테이지 통화 한 판에서 먼저 건넬 수 있는 수. 여자친구 통화는 세지 않는다",
    ),
    (
        "call.reaction.quiet_seconds",
        "2",
        "앱이 반응을 요청하기 전에 기다리는 조용한 시간(초). 말하는 중·답 받는 중이면 요청하지 않는다",
    ),
)


def upgrade() -> None:
    op.add_column(
        "video_chatting",
        sa.Column("aside_count", sa.SmallInteger(), nullable=False, server_default="0"),
    )
    op.add_column(
        "video_chatting",
        sa.Column("aside_last_at", sa.DateTime(timezone=True), nullable=True),
    )
    bind = op.get_bind()
    for key, value, description in SETTINGS:
        bind.execute(
            sa.text(
                "INSERT INTO app_config (key, value, is_public, description) "
                "VALUES (:key, :value, true, :description) "
                "ON CONFLICT (key) DO NOTHING"
            ),
            {"key": key, "value": value, "description": description},
        )


def downgrade() -> None:
    op.get_bind().execute(
        sa.text("DELETE FROM app_config WHERE key IN :keys").bindparams(
            sa.bindparam("keys", expanding=True)
        ),
        {"keys": [key for key, _, _ in SETTINGS]},
    )
    op.drop_column("video_chatting", "aside_last_at")
    op.drop_column("video_chatting", "aside_count")
