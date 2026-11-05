"""TNK 콘솔의 '포인트지급 테스트'를 통과시킨다 — tnk 공급자에 test_user_prefix 를 더한다(2026-11-06).

TNK 는 게시시작 전에 리워드 테스트를 요구하고, 그 테스트는 md_user_nm=TNK_TEST… 로 콜백을 보낸다.
회원 번호가 아니라 400 으로 거절되면 게시할 수 없다. 서명이 맞는 테스트 값은 200 으로 답하고 지급하지 않는다
(`services.credit.offerwall`). tnk 설정이 없거나 이미 값이 있으면 아무것도 바꾸지 않는다.

Revision ID: 187_offerwall_tnk_test_user
Revises: 186_partner_ui_copy
Create Date: 2026-11-06
"""

import json

import sqlalchemy as sa
from alembic import op


revision = "187_offerwall_tnk_test_user"
down_revision = "186_partner_ui_copy"
branch_labels = None
depends_on = None

KEY = "offerwall.providers"
PREFIX = "TNK_TEST"


def _update(add: bool) -> None:
    conn = op.get_bind()
    raw = conn.execute(sa.text("SELECT value FROM app_config WHERE key = :key"), {"key": KEY}).scalar()
    if not raw or not raw.strip():
        return
    table = json.loads(raw)
    tnk = table.get("tnk")
    if not isinstance(tnk, dict):
        return
    if add:
        if "test_user_prefix" in tnk:
            return
        tnk["test_user_prefix"] = PREFIX
    else:
        if tnk.get("test_user_prefix") != PREFIX:
            return
        del tnk["test_user_prefix"]
    conn.execute(
        sa.text("UPDATE app_config SET value = :value WHERE key = :key"),
        {"value": json.dumps(table, ensure_ascii=False), "key": KEY},
    )


def upgrade() -> None:
    _update(True)


def downgrade() -> None:
    _update(False)
