"""TNK 무료 충전소를 테스터 계정에만 켠다(2026-11-06 사용자 지시).

dev 가 실서버라 처음엔 사용자 본인 계정에만 연다(`test_member_ids`). 회원 번호를 레포에 적지 않고,
가입 이메일의 md5 로 찾는다 — 이메일을 코드에 남기지 않으려고. 그 회원이 없으면 아무것도 바꾸지
않는다(빈 테스터 목록은 "전원에게 열림"이라 그대로 켜면 안 된다). 운영자가 이미 바꾼 값(`{}` 이 아님)은
덮지 않는다. 서명 규격은 TNK 공식 가이드(`md_chk = MD5(app_key + md_user_nm + seq_id)`), 시크릿은
`OFFERWALL_SECRET_TNK`(.env). 전원에게 열려면 `test_member_ids` 를 비운다.

Revision ID: 184_offerwall_tnk_testers
Revises: 183_offerwall_reward
Create Date: 2026-11-06
"""

import json

import sqlalchemy as sa
from alembic import op


revision = "184_offerwall_tnk_testers"
down_revision = "183_offerwall_reward"
branch_labels = None
depends_on = None

KEY = "offerwall.providers"
#: md5(lower(이메일)) — 사용자 본인 계정.
TESTER_EMAIL_MD5 = "03869843b5758538eaa9b8c88d46352a"
TNK = {
    "enabled": True,
    "title": "무료 충전소",
    # 앱은 TNK SDK 로 열고 이 주소는 열지 않는다. 목록에 내려가려면 https 주소가 있어야 해서 둔 자리다.
    "launch_url": "https://www.tnkfactory.com/?user={user_key}",
    "user_param": "md_user_nm",
    "txn_param": "seq_id",
    "reward_param": "pay_pnt",
    "sign_param": "md_chk",
    "sign_fields": ["md_user_nm", "seq_id"],
    "sign_algo": "md5",
    "secret_position": "prefix",
    "max_reward": 5000,
    "ok_body": "OK",
    "dup_body": "OK",
}


def upgrade() -> None:
    conn = op.get_bind()
    current = conn.execute(sa.text("SELECT value FROM app_config WHERE key = :key"), {"key": KEY}).scalar()
    if current is None or current.strip() not in ("", "{}"):
        return
    ids = [
        row[0]
        for row in conn.execute(
            sa.text(
                "SELECT id FROM member WHERE md5(lower(email)) = :digest "
                "AND coalesce(status, '') <> 'guest' ORDER BY id"
            ),
            {"digest": TESTER_EMAIL_MD5},
        )
    ]
    if not ids:
        return
    value = json.dumps({"tnk": {**TNK, "test_member_ids": ids}}, ensure_ascii=False)
    conn.execute(sa.text("UPDATE app_config SET value = :value WHERE key = :key"), {"value": value, "key": KEY})


def downgrade() -> None:
    op.execute(sa.text("UPDATE app_config SET value = '{}' WHERE key = :key").bindparams(key=KEY))
