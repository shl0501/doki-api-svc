"""홈 칩(남자·여자·애니·기타) 이름에 광둥어(yue)를 넣는다.

광둥어를 연 뒤(189) 실서버를 언어별로 훑어보니, 칩 이름만 yue 가 없어 한국어("남자")로 떨어졌다
(`CharacterCategory.label` 은 요청 언어 → ko 순). 운영자가 이미 적은 yue 는 덮지 않는다.
downgrade 는 이 리비전이 넣은 값만 지운다.

Revision ID: 191_category_labels_yue
Revises: 190_subscription_banner
Create Date: 2026-11-07
"""

from __future__ import annotations

import json

import sqlalchemy as sa
from alembic import op

revision = "191_category_labels_yue"
down_revision = "190_subscription_banner"
branch_labels = None
depends_on = None

YUE = {"male": "男", "female": "女", "anime": "動漫", "other": "其他"}


def _rows(conn):
    for key, labels in conn.execute(sa.text("SELECT key, labels FROM character_category")).all():
        yield key, (json.loads(labels) if isinstance(labels, str) else dict(labels or {}))


def _write(conn, key, labels):
    conn.execute(
        sa.text("UPDATE character_category SET labels = CAST(:labels AS JSONB) WHERE key = :key")
        if conn.dialect.name == "postgresql"
        else sa.text("UPDATE character_category SET labels = :labels WHERE key = :key"),
        {"labels": json.dumps(labels, ensure_ascii=False), "key": key},
    )


def upgrade() -> None:
    conn = op.get_bind()
    for key, labels in _rows(conn):
        if key in YUE and not labels.get("yue"):
            _write(conn, key, {**labels, "yue": YUE[key]})


def downgrade() -> None:
    conn = op.get_bind()
    for key, labels in _rows(conn):
        # YUE 에 없는 카테고리(운영자가 더한 것)는 None == None 이 되어 없는 yue 를 빼려다 KeyError 가 났다.
        if key in YUE and labels.get("yue") == YUE[key]:
            labels.pop("yue")
            _write(conn, key, labels)
