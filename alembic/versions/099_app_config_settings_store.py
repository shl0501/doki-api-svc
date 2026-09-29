"""app_config 를 운영 설정 저장소로 만든다.

지금까지 `GET /api/v1/app/config` 는 표 전체를 인증 없이 내려줬다. 행이 가격 하나뿐일
때는 문제가 없었지만, 코드에 박혀 있던 정책 값(게스트 한도·노출 목록 등)을 이 표로
옮기면 전부 공개된다. 그래서 행마다 공개 여부를 두고 기본을 비공개로 한다.

옮겨 오는 값 가운데 셋은 지금까지 환경변수였다. 배포 env 가 코드 기본값과 다른 값을
넣어 두었을 수 있으므로, 이 마이그레이션이 도는 프로세스의 환경변수를 먼저 보고 없을
때만 코드 기본값을 넣는다 — 옮기는 동안 동작이 바뀌지 않아야 한다. 이미 있는 행은
덮어쓰지 않는다.

Revision ID: 099_app_config_settings_store
Revises: 098_item_audience_rating
Create Date: 2026-09-29
"""

import os

import sqlalchemy as sa
from alembic import op


revision = "099_app_config_settings_store"
down_revision = "098_item_audience_rating"
branch_labels = None
depends_on = None


PRICE_KEY = "price.call_action_cost"
PRICE_DESCRIPTION = "특별행동 영상 한 편의 크레딧 가격"
NEW_KEYS = [
    "guest.call_limit",
    "guest.shorts_limit",
    "stage.min_clips",
    "photo.cooldown_turns",
    "character.hidden_ids",
    "credit.bonus_expire_days",
    "payment.self_cancel_days",
]


def _non_negative_int(env_name: str, default: int) -> str:
    raw = os.environ.get(env_name, "").strip()
    if not raw:
        return str(default)
    value = int(raw)
    if value < 0:
        raise RuntimeError(f"{env_name} must not be negative: {raw!r}")
    return str(value)


def _id_list(env_name: str, default: str) -> str:
    raw = os.environ.get(env_name)
    if raw is None:
        return default
    ids = [part.strip() for part in raw.split(",") if part.strip()]
    if any(not part.isdigit() or int(part) <= 0 for part in ids):
        raise RuntimeError(f"{env_name} must be comma-separated positive ids: {raw!r}")
    return ",".join(ids)


def _rows() -> list[dict]:
    return [
        {
            "key": "guest.call_limit",
            "value": "3",
            "is_public": True,
            "description": "게스트가 가입 없이 걸 수 있는 통화 수. 서버가 센다",
        },
        {
            "key": "guest.shorts_limit",
            "value": "3",
            "is_public": True,
            "description": "게스트가 볼 수 있는 쇼츠 수. 앱이 센다(서버는 목록을 자르지 않는다)",
        },
        {
            "key": "stage.min_clips",
            "value": "10",
            "is_public": False,
            "description": "라이브 클립이 이 편수 미만인 단계는 통화할 수 없는 것으로 본다",
        },
        {
            "key": "photo.cooldown_turns",
            "value": _non_negative_int("PHOTO_COOLDOWN_TURNS", 0),
            "is_public": False,
            "description": "직전 사진 이후 이만큼의 텍스트 턴이 쌓여야 다음 사진을 보낸다. 0 이면 매 턴",
        },
        {
            "key": "character.hidden_ids",
            "value": _id_list("HIDDEN_CHARACTER_IDS", "1"),
            "is_public": False,
            "description": "목록·탐색·검색에서 감출 캐릭터 id(쉼표 구분). 상세 조회와 통화는 막지 않는다",
        },
        {
            "key": "credit.bonus_expire_days",
            "value": _non_negative_int("CREDIT_BONUS_EXPIRE_DAYS", 0),
            "is_public": False,
            "description": "충전 보너스 크레딧의 유효기간(일). 0 이면 무기한",
        },
        {
            "key": "payment.self_cancel_days",
            "value": "7",
            "is_public": False,
            "description": "결제 승인 뒤 회원이 직접 취소할 수 있는 기간(일)",
        },
    ]


def upgrade() -> None:
    op.add_column(
        "app_config",
        sa.Column("is_public", sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    op.add_column("app_config", sa.Column("description", sa.Text(), nullable=True))
    op.add_column(
        "app_config",
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
    )

    bind = op.get_bind()
    # 앱이 이미 읽고 있는 값이다. 비공개로 돌리면 가격 표시가 사라진다.
    bind.execute(
        sa.text(
            "UPDATE app_config SET is_public = true, description = :description "
            "WHERE key = :key"
        ),
        {"key": PRICE_KEY, "description": PRICE_DESCRIPTION},
    )
    insert = sa.text(
        "INSERT INTO app_config (key, value, is_public, description) "
        "VALUES (:key, :value, :is_public, :description) "
        "ON CONFLICT (key) DO NOTHING"
    )
    for row in _rows():
        bind.execute(insert, row)


def downgrade() -> None:
    bind = op.get_bind()
    bind.execute(
        sa.text("DELETE FROM app_config WHERE key = ANY(:keys)"),
        {"keys": NEW_KEYS},
    )
    op.drop_column("app_config", "updated_at")
    op.drop_column("app_config", "description")
    op.drop_column("app_config", "is_public")
