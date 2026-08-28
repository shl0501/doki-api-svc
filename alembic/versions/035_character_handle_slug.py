"""핸들을 chat-svc 슬러그와 같게 맞춘다.

지금까지 우리 핸들(`seoyeon`)과 chat-svc 슬러그(`lee-seoyeon`)가 달라서, 둘을 잇는
`chat_character_id` 를 사람이 손으로 채워야 했다. 규칙이 일정하지도 않다 —
`sera` 는 `park-sera`, `jian` 은 `seo-jian` 이라 자동 변환이 안 된다. 양쪽을 같은
문자열로 통일하면 그 이음매가 사라진다.

**지우고 다시 넣지 않는다.** 같은 행의 handle 만 바꾼다. id 를 바꾸면 대화 이력·
팔로우·클립이 전부 끊긴다. 이름·나이·설명·직업·음성은 건드리지 않는다 — 손질된
문구가 있을 수 있고, 이 마이그레이션이 할 일은 식별자 정리뿐이다.

chat-svc 쪽 판(playthrough)은 슬러그로 묶여 있고 그 값은 안 바뀌므로 진행 중인
대화도 그대로 이어진다.
"""

import sqlalchemy as sa
from alembic import op

revision = "035_character_handle_slug"
down_revision = "034_character_active"
branch_labels = None
depends_on = None

#: 옛 핸들 -> chat-svc 슬러그(= 새 핸들).
#: chat-svc `GET /v1/characters` 가 실제로 발행한 5인과 대조해 만든 표다.
RENAMES = {
    "seoyeon": "lee-seoyeon",
    "haeun": "lee-haeun",
    "somin": "han-somin",
    "sera": "park-sera",
    "jian": "seo-jian",
}


def _handle_id(connection, handle: str) -> int | None:
    return connection.scalar(
        sa.text('SELECT id FROM "character" WHERE handle = :handle'), {"handle": handle}
    )


def upgrade() -> None:
    connection = op.get_bind()
    for old, new in RENAMES.items():
        old_id = _handle_id(connection, old)
        new_id = _handle_id(connection, new)

        if old_id is not None and new_id is not None:
            # 두 행을 합치면 어느 이력을 살릴지 사람이 정해야 한다. 여기서 멈춘다.
            raise RuntimeError(
                f"handle 충돌: '{old}' 와 '{new}' 가 모두 있다."
                " 두 행을 수기로 정리한 뒤 다시 실행해야 한다."
            )
        if old_id is None:
            # 이미 새 핸들이거나 그 캐릭터가 없다. 매핑만 맞춰 둔다.
            if new_id is not None:
                connection.execute(
                    sa.text(
                        'UPDATE "character" SET chat_character_id = :slug'
                        " WHERE id = :id AND chat_character_id IS DISTINCT FROM :slug"
                    ),
                    {"id": new_id, "slug": new},
                )
            continue

        connection.execute(
            sa.text(
                'UPDATE "character" SET handle = :new, chat_character_id = :new'
                " WHERE id = :id"
            ),
            {"id": old_id, "new": new},
        )


def downgrade() -> None:
    connection = op.get_bind()
    for old, new in RENAMES.items():
        new_id = _handle_id(connection, new)
        if new_id is None:
            continue
        connection.execute(
            sa.text('UPDATE "character" SET handle = :old WHERE id = :id'),
            {"id": new_id, "old": old},
        )
    # chat_character_id 는 되돌리지 않는다. 그 값은 chat-svc 콘텐츠를 가리키는
    # 사실이지 우리 핸들의 파생물이 아니다.
