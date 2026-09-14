"""chatting_room (member_id, character_id) 유니크 — 회원·캐릭터당 방 1개

Revision ID: 077_chatting_room_pair_unique
Revises: 076_lifecycle_completion_inbox

모델에 `uq_chatting_room_member_character` 를 추가한다. 지금까지 중복 방이 생기지
않은 것은 데이터 모델이 막아서가 아니라, 방을 만드는 경로가 자문 잠금
(`pg_advisory_xact_lock`)을 먼저 잡던 순서 덕이었다 — 그 순서가 달라지면 곧바로
중복이 열린다. 제약을 저장소에 둬서 순서에 기대지 않게 한다.

이미 중복 방이 있는 DB 에서는 유니크 인덱스 생성이 실패하므로 먼저 병합한다.
(member_id, character_id) 별로 id 가 가장 작은 방을 생존자로 남기고,
`chatting_room.id` 를 참조하는 FK(둘뿐이다 — `chatting_history.chatting_room_id`,
`chat_stream_turn.chatting_room_id`)를 생존자로 재지정한 뒤 나머지 방을 지운다.
그 두 FK 는 `ON DELETE CASCADE` 라, 재지정 없이 지우면 이력이 함께 사라진다.
생존자의 `last_chatting_id` 는 병합된 이력 중 최신으로 다시 계산한다
(`logical_time` 과 같은 `COALESCE(occurred_at, created_at)` 순서).

주의(downgrade 한계): downgrade 는 유니크 제약만 제거한다. 병합으로 지운 방과
그 방에서 옮겨 담은 이력의 원래 소속은 복원할 수 없다 — 어느 이력이 어느 방에서
왔는지에 대한 정보를 남기지 않기 때문이다.
"""

import sqlalchemy as sa
from alembic import op

revision = "077_chatting_room_pair_unique"
down_revision = "076_lifecycle_completion_inbox"
branch_labels = None
depends_on = None


def _bounds() -> None:
    if op.get_bind().dialect.name == "postgresql":
        op.execute("SET LOCAL lock_timeout = '500ms'")
        op.execute("SET LOCAL statement_timeout = '10s'")


def _merge_duplicate_rooms() -> None:
    """(member_id, character_id) 별 중복 방을 최소 id 생존자로 병합한다."""
    bind = op.get_bind()
    survivors = bind.execute(
        sa.text(
            "SELECT member_id, character_id, MIN(id) AS survivor_id "
            "FROM chatting_room GROUP BY member_id, character_id "
            "HAVING COUNT(*) > 1"
        )
    ).fetchall()
    # chatting_room.id 를 참조하는 FK 전부. 새 참조 테이블이 생기면 여기에 더한다.
    referencing_tables = ("chatting_history", "chat_stream_turn")
    for member_id, character_id, survivor_id in survivors:
        params = {
            "member_id": member_id,
            "character_id": character_id,
            "survivor_id": survivor_id,
        }
        for table in referencing_tables:
            bind.execute(
                sa.text(
                    f"UPDATE {table} SET chatting_room_id = :survivor_id "
                    "WHERE chatting_room_id IN ("
                    "SELECT id FROM chatting_room "
                    "WHERE member_id = :member_id AND character_id = :character_id "
                    "AND id <> :survivor_id)"
                ),
                params,
            )
        bind.execute(
            sa.text(
                "UPDATE chatting_room SET last_chatting_id = ("
                "SELECT h.id FROM chatting_history h "
                "WHERE h.chatting_room_id = :survivor_id "
                "ORDER BY COALESCE(h.occurred_at, h.created_at) DESC, h.id DESC "
                "LIMIT 1) "
                "WHERE id = :survivor_id"
            ),
            params,
        )
        bind.execute(
            sa.text(
                "DELETE FROM chatting_room "
                "WHERE member_id = :member_id AND character_id = :character_id "
                "AND id <> :survivor_id"
            ),
            params,
        )


def upgrade() -> None:
    _bounds()
    _merge_duplicate_rooms()
    op.create_unique_constraint(
        "uq_chatting_room_member_character",
        "chatting_room",
        ["member_id", "character_id"],
    )


def downgrade() -> None:
    _bounds()
    # 병합으로 지운 방은 복원하지 않는다 — 어느 이력이 어느 방에서 왔는지 모른다.
    op.drop_constraint(
        "uq_chatting_room_member_character", "chatting_room", type_="unique"
    )
