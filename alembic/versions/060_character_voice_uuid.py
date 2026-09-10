"""캐릭터→성우 매핑을 `voice` 표에서 `character.voice_id`(voice-svc Voice UUID)로 옮긴다.

`voice` 표는 001 이 만든 자리표시자였다 — `id`·`description` 두 컬럼에 캐릭터당 행 하나를
붙여 두고, 039 에서 실제 값(voice-svc 의 영구 Voice UUID)을 담을 `voice_set` 을 얹었다.
런타임에서 이 표를 읽는 곳은 통화 세션을 열 때 chat-svc 에 실어 보낼 UUID 를 찾는
`chat_svc._voice_set_for` 하나뿐이고, 공개 API 어디에도 노출되지 않는다. 캐릭터마다
성우 행이 1:1 로 붙어 있어 정규화의 이득도 없었다.

그래서 UUID 를 `character.voice_id` 에 직접 담는다. 컬럼 이름은 그대로 두되 타입이
BIGINT(FK → voice.id) 에서 UUID 로 바뀌고, **NULL 을 허용한다** — NULL 은 "이 캐릭터의
통화는 음성 없이(자막만) 돈다"는 뜻으로, 옛 `voice.voice_set IS NULL` 의 의미를 그대로
잇는다. voice-svc 는 다른 DB 를 쓰므로 FK 는 없다. 조인이 사라졌으므로 인덱스도 다시
만들지 않는다(`character.id` 로만 읽는다).

백필은 `voice.voice_set` 을 UUID 로 해석할 수 있는 행에만 값을 준다. NULL·공백·UUID 모양이
아닌 문자열은 NULL 로 남긴다 — 통화를 깨는 대신 자막 폴백으로 보내는 기존 계약과 같다.
새 DB 에서는 039·044 가 먼저 돌아 표 모양을 만든 뒤 여기서 지우므로 그 둘은 이력으로
남긴다. 값의 정본은 시드 번들(data/seed/content.json)이며 이 리비전부터 `character` 블록에
UUID 문자열로 실린다.

세션 오픈 본문의 키도 `voiceSet` → `voiceId` 로 바뀐다(chat-svc 가 두 이름을 모두 받는
expand 가 먼저 배포된 뒤 이 리비전을 배포한다).

downgrade 는 `voice` 표(039 시점 모양)와 BIGINT `character.voice_id` 를 되살리되 값은 돌려주지
못한다. `voice` 행과 매핑이 필요하면 이 리비전 이전의 시드 번들(git 이력)에서 다시 넣는다.
001 과 달리 되살린 `voice_id` 는 NULL 허용이다 — 채울 값이 없는 NOT NULL 은 곧바로 실패한다.

Revision ID: 060_character_voice_uuid
Revises: 059_durable_call_finalization
Create Date: 2026-09-08
"""

import sqlalchemy as sa

from alembic import op

revision = "060_character_voice_uuid"
down_revision = "059_durable_call_finalization"
branch_labels = None
depends_on = None

TABLE = "character"
#: 001 은 FK 를 무명으로 만들었다(PG 기본명 `character_voice_id_fkey`). 이름을 짐작하지
#: 않고 카탈로그에서 찾아 지운다(044 가 information_schema 를 조회한 것과 같은 이유).
_FIND_VOICE_FK = sa.text(
    """
    SELECT con.conname
    FROM pg_constraint AS con
    JOIN pg_attribute AS att
      ON att.attrelid = con.conrelid AND att.attnum = ANY (con.conkey)
    WHERE con.conrelid = 'character'::regclass
      AND con.contype = 'f'
      AND att.attname = 'voice_id'
    """
)
_UUID_PATTERN = "^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$"


def upgrade() -> None:
    # 1) 새 UUID 컬럼을 nullable 로 더한다(038 과 같은 이유 — 기존 행이 있다).
    op.add_column(TABLE, sa.Column("voice_uuid", sa.Uuid(as_uuid=True), nullable=True))

    # 2) voice.voice_set 이 UUID 모양인 행만 옮긴다. 나머지는 NULL(자막 폴백).
    op.execute(
        f"""
        UPDATE character AS c
        SET voice_uuid = btrim(v.voice_set)::uuid
        FROM voice AS v
        WHERE v.id = c.voice_id
          AND v.voice_set IS NOT NULL
          AND btrim(v.voice_set) ~* '{_UUID_PATTERN}'
        """
    )

    # 3) 옛 BIGINT 컬럼의 인덱스·FK 를 지우고 컬럼을 지운다.
    op.drop_index("ix_character_voice_id", table_name=TABLE)
    fk_name = op.get_bind().scalar(_FIND_VOICE_FK)
    if fk_name:
        op.drop_constraint(fk_name, TABLE, type_="foreignkey")
    op.drop_column(TABLE, "voice_id")

    # 4) 새 컬럼이 옛 이름을 잇는다. 인덱스는 만들지 않는다(조인이 없다).
    op.alter_column(
        TABLE,
        "voice_uuid",
        new_column_name="voice_id",
        existing_type=sa.Uuid(as_uuid=True),
        existing_nullable=True,
    )

    # 5) 아무도 참조하지 않는 표를 지운다.
    op.drop_table("voice")


def downgrade() -> None:
    # 모양만 되살린다. voice 행·매핑 값은 이 리비전 이전의 시드 번들에서 다시 넣는다.
    op.create_table(
        "voice",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("voice_set", sa.Text(), nullable=True),
        sa.PrimaryKeyConstraint("id"),
    )
    op.alter_column(
        TABLE,
        "voice_id",
        new_column_name="voice_uuid",
        existing_type=sa.Uuid(as_uuid=True),
        existing_nullable=True,
    )
    # 001 은 NOT NULL 이었지만 채울 값이 없다 — nullable 로 되살린다.
    op.add_column(TABLE, sa.Column("voice_id", sa.BigInteger(), nullable=True))
    op.create_foreign_key("character_voice_id_fkey", TABLE, "voice", ["voice_id"], ["id"])
    op.create_index("ix_character_voice_id", TABLE, ["voice_id"], unique=False)
    op.drop_column(TABLE, "voice_uuid")
