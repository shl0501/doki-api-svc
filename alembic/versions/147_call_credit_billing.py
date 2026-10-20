"""통화에 크레딧을 받고, 가입·출석 보너스를 주고, 특별행동 private 가격을 따로 둔다(2026-10-21 대표 지시).

왜: 지금까지 서버는 통화에 크레딧을 받지 않았다(115 가 통화 가격 행을 일부러 넣지 않은 이유).
이제 받는다.

- 스테이지 도전(새 통화) 한 번에 `price.call_credit_cost`.
- 여자친구 통화는 1분에 `price.girlfriend_call_per_minute`. 1분씩 **앞으로** 산다 —
  `video_chatting.billed_until` 까지는 이미 낸 시간이고, 지나면 다음 tick·턴이 다음 1분을 산다.
  몇 분째인지(`billed_minutes`)가 원장 멱등 키(`call:{id}:min:{n}`)의 n 이다.
- 소셜 가입으로 새 회원이 생기면 `promo.signup_bonus_credits` 만큼 무상 크레딧.
- 여자친구의 private 특별행동은 한 편에 `price.private_action_cost`.
- `ios.private_actions_enabled`: iOS 에서 빼던 private 특별행동을 서버에서 켜는 스위치. 꺼진 채로
  넣는다(오늘 동작 그대로). 성인 등급 숨김은 이 스위치와 무관하다.
- MY 탭 출석 보상: `member_attendance`(회원·한국 날짜마다 한 줄) 와 `promo.attendance.enabled`(true)·
  `promo.attendance.rewards`([10,10,20,20,30,30,50]). 출석 크레딧은 만료가 없다.

`price.call_retry_cost` 는 앱이 재도전 가격을 그리는 값일 뿐이다. 서버는 새 통화 시작을
`price.call_credit_cost` 로 받는다.

전부 공개 행이다(앱이 가격을 그린다). 가격 행을 0 으로 바꾸면 그 과금이 꺼진다. 운영자가 먼저
넣어 둔 값은 덮지 않는다.

되돌리기: downgrade 는 출석 표, 두 컬럼, 여덟 행을 지운다. 과금만 멈추려면 행 값을 "0" 으로 둔다
(설정 캐시 30초 뒤 반영, 돈이 움직이는 자리는 트랜잭션에서 바로 읽는다).

Revision ID: 147_call_credit_billing
Revises: 146_four_action_tab_labels
Create Date: 2026-10-21
"""

import sqlalchemy as sa
from alembic import op


revision = "147_call_credit_billing"
down_revision = "146_four_action_tab_labels"
branch_labels = None
depends_on = None


# (key, value, description) — 전부 공개. 설명은 app/services/app_settings.py 선언과 같다.
PUBLIC_KEYS = [
    ("price.call_credit_cost", "30", "스테이지 도전(새 통화) 한 번의 크레딧 가격. 0 이면 받지 않는다"),
    ("price.call_retry_cost", "30", "재도전 가격 표시용. 서버는 새 통화 시작을 price.call_credit_cost 로 받는다"),
    ("price.girlfriend_call_per_minute", "30", "여자친구 통화 1분의 크레딧 가격. 0 이면 받지 않는다"),
    ("promo.signup_bonus_credits", "200", "소셜 가입으로 새 회원이 생길 때 주는 무상 크레딧. 0 이면 주지 않는다"),
    ("price.private_action_cost", "10", "여자친구의 private 특별행동 한 편의 크레딧 가격"),
    (
        "ios.private_actions_enabled",
        "false",
        "iOS 에도 private(스페셜) 특별행동을 잠금·가격과 함께 보낸다. false 면 iOS 목록에서 뺀다",
    ),
    ("promo.attendance.enabled", "true", "MY 탭 출석 보상을 연다. false 면 카드를 숨기고 출석을 받지 않는다"),
    ("promo.attendance.rewards", "[10,10,20,20,30,30,50]", "출석 1~7일차 무상 크레딧(JSON 배열 일곱 칸). 만료 없음"),
]


def upgrade() -> None:
    op.add_column(
        "video_chatting",
        sa.Column("billed_until", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "video_chatting",
        sa.Column("billed_minutes", sa.Integer(), nullable=False, server_default="0"),
    )

    op.create_table(
        "member_attendance",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column(
            "member_id",
            sa.BigInteger(),
            sa.ForeignKey("member.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("attend_date", sa.Date(), nullable=False),
        sa.Column("day_index", sa.SmallInteger(), nullable=False),
        sa.Column("granted", sa.Integer(), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.UniqueConstraint("member_id", "attend_date", name="uq_member_attendance_day"),
        sa.CheckConstraint("day_index BETWEEN 1 AND 7", name="ck_member_attendance_day_index"),
    )
    op.create_index("ix_member_attendance_member_id", "member_attendance", ["member_id"])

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
    op.drop_index("ix_member_attendance_member_id", table_name="member_attendance")
    op.drop_table("member_attendance")
    op.drop_column("video_chatting", "billed_minutes")
    op.drop_column("video_chatting", "billed_until")
