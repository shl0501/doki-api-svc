"""해외 접속자의 성인 콘텐츠 자기 신고 기록과 지역 차단 설정.

왜: 해외(KR 아님) 사용자는 한국 휴대폰 본인인증(KCP)을 받을 수 없다. 사용자 결정(2026-10-07)
으로 해외 접속은 "18세 이상입니까?" 예/아니오 자기 신고만으로 성인 콘텐츠를 연다. 국내는
지금처럼 본인인증 성인만 본다.

- `member.adult_self_declared_at`·`_country`·`_region`: 신고 시각과 그때의 접속 국가·주.
  거짓 신고의 책임은 약관에 있고, 이 칸은 그 기록이다.
- `app_config` 세 행(비공개): 자기 신고 스위치, 막을 나라, 막을 미국 주.
  미국 주 기본값은 성인 사이트 연령확인법이 있는 주다(2026-10 기준 확인 필요 — 법률 검토 권고).

Revision ID: 119_overseas_adult_self_declare
Revises: 118_overseas_paypal_pricing
Create Date: 2026-10-07
"""

import sqlalchemy as sa
from alembic import op


revision = "119_overseas_adult_self_declare"
down_revision = "118_overseas_paypal_pricing"
branch_labels = None
depends_on = None


BLOCKED_US_REGIONS = (
    "TX,UT,LA,MS,AR,VA,MT,NC,ID,FL,IN,KY,NE,AL,KS,OK,SC,TN,GA,SD,WY,ND,MO,AZ"
)

# (key, value, description) — 전부 비공개. 클라이언트는 판정 결과(`adult_gate`)만 받는다.
KEYS = [
    (
        "adult.overseas_self_declare_enabled",
        "true",
        "해외(KR 아님) 접속자가 '18세 이상' 자기 신고로 성인 콘텐츠를 보게 한다. false 면 해외도 본인인증만",
    ),
    (
        "adult.blocked_countries",
        "",
        "해외 성인 콘텐츠를 막을 나라(ISO 3166-1 alpha-2, 쉼표 구분). KR 은 적어도 무시한다",
    ),
    (
        "adult.blocked_us_regions",
        BLOCKED_US_REGIONS,
        "성인 콘텐츠를 막을 미국 주(ISO 3166-2 하위 코드, 쉼표 구분). 성인 사이트 연령확인법 주",
    ),
]


def upgrade() -> None:
    op.add_column(
        "member", sa.Column("adult_self_declared_at", sa.DateTime(timezone=True), nullable=True)
    )
    op.add_column(
        "member", sa.Column("adult_self_declared_country", sa.String(2), nullable=True)
    )
    op.add_column(
        "member", sa.Column("adult_self_declared_region", sa.String(3), nullable=True)
    )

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
        {"key": key, "value": value, "is_public": False, "description": description}
        for key, value, description in KEYS
        if key not in existing  # 운영자가 먼저 넣어 둔 값은 덮지 않는다
    ]
    if rows:
        op.bulk_insert(table, rows)


def downgrade() -> None:
    conn = op.get_bind()
    for key, _value, _description in KEYS:
        conn.execute(sa.text("DELETE FROM app_config WHERE key = :key"), {"key": key})
    op.drop_column("member", "adult_self_declared_region")
    op.drop_column("member", "adult_self_declared_country")
    op.drop_column("member", "adult_self_declared_at")
