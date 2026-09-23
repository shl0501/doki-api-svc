"""캐릭터 음성을 언어별 voice-svc Voice UUID 묶음으로 옮긴다(ADR-0025).

060 은 `character.voice_id` 에 voice-svc Voice UUID 하나를 직접 뒀다 — 캐릭터당 목소리
하나. 이제 회원 언어에 따라 다른 Voice 로 통화해야 하므로(voice-svc 의 Voice 는 언어
특화 모델 하나다) 매핑 표가 다시 필요하다.

- `character_voice`: 캐릭터 음성 묶음(운영자용 `name`). 캐릭터가 `character.voice_id`
  (BIGINT FK, nullable)로 가리킨다. 여러 캐릭터가 같은 묶음을 가리킬 수 있다.
- `character_voice_language`: 묶음 × 언어 → voice-svc Voice UUID. `(묶음, 언어)` 유일.
  언어 토큰은 chat-svc `chapter_runs.locale` 과 같은 문법만 CHECK 로 검사한다 —
  허용 목록은 운영자가 행을 넣는 것으로 정해진다.

백필: `character.voice_id` 가 있는 캐릭터마다 묶음 한 개(`name` = handle, 없으면
`character-<id>`)와 `ko` 행 하나(옛 UUID)를 만든다. 이 리비전 이전의 통화는 전부
한국어였으므로 'ko' 는 사실과 일치한다. NULL 이던 캐릭터는 묶음도 NULL 로 남는다 —
060 에서는 자막 폴백이었지만 이제는 통화가 409 로 거절된다(ADR-0025).

컬럼 교체는 060 과 같은 순서를 뒤집어 쓴다: 새 BIGINT 컬럼을 nullable 로 더해 백필 →
옛 UUID 컬럼 drop → 새 컬럼을 옛 이름으로 rename → FK·인덱스.

downgrade 는 값을 복구한다: `ko` 행의 UUID 를 되살린 UUID 컬럼에 넣고 두 표를 지운다.
다른 언어 행은 사라진다.

Revision ID: 093_character_voice_language
Revises: 092_consent_document_region
Create Date: 2026-09-23
"""

import sqlalchemy as sa

from alembic import op

revision = "093_character_voice_language"
down_revision = "092_consent_document_region"
branch_labels = None
depends_on = None

TABLE = "character"
LANGUAGE_TAG_PATTERN = "^[a-z]{2,3}(-[A-Za-z0-9]{2,8})?$"


def upgrade() -> None:
    op.create_table(
        "character_voice",
        sa.Column("id", sa.BigInteger(), autoincrement=True, primary_key=True),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=True
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=True
        ),
    )
    op.create_table(
        "character_voice_language",
        sa.Column("id", sa.BigInteger(), autoincrement=True, primary_key=True),
        sa.Column(
            "character_voice_id",
            sa.BigInteger(),
            sa.ForeignKey("character_voice.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("language", sa.String(length=16), nullable=False),
        sa.Column("voice_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.UniqueConstraint("character_voice_id", "language", name="uq_character_voice_language"),
        sa.CheckConstraint(
            f"language ~ '{LANGUAGE_TAG_PATTERN}'", name="ck_character_voice_language_tag"
        ),
    )
    op.create_index(
        "ix_character_voice_language_character_voice_id",
        "character_voice_language",
        ["character_voice_id"],
    )

    # 1) 새 BIGINT 컬럼을 nullable 로 더한다(기존 행이 있다).
    op.add_column(TABLE, sa.Column("character_voice_id", sa.BigInteger(), nullable=True))

    # 2) 옛 UUID 가 있는 캐릭터마다 묶음 + ko 행을 만들고 캐릭터가 그 묶음을 가리키게 한다.
    #    행이 몇 개 안 되므로(캐릭터 수) 한 줄씩 돈다 — 이름 조인으로 묶음을 되찾는
    #    SQL 한 방보다 읽기 쉽고 handle 이 비었거나 겹치는 경우를 따지지 않아도 된다.
    bind = op.get_bind()
    rows = bind.execute(
        sa.text(
            "SELECT id, handle, voice_id FROM character "
            "WHERE voice_id IS NOT NULL ORDER BY id"
        )
    ).all()
    for character_id, handle, voice_uuid in rows:
        name = (handle or "").strip() or f"character-{character_id}"
        bundle_id = bind.execute(
            sa.text("INSERT INTO character_voice (name) VALUES (:name) RETURNING id"),
            {"name": name},
        ).scalar_one()
        bind.execute(
            sa.text(
                "INSERT INTO character_voice_language (character_voice_id, language, voice_id) "
                "VALUES (:bundle_id, 'ko', :voice_uuid)"
            ),
            {"bundle_id": bundle_id, "voice_uuid": voice_uuid},
        )
        bind.execute(
            sa.text("UPDATE character SET character_voice_id = :bundle_id WHERE id = :id"),
            {"bundle_id": bundle_id, "id": character_id},
        )

    # 3) 옛 UUID 컬럼을 지우고 새 컬럼이 옛 이름을 잇는다.
    op.drop_column(TABLE, "voice_id")
    op.alter_column(
        TABLE,
        "character_voice_id",
        new_column_name="voice_id",
        existing_type=sa.BigInteger(),
        existing_nullable=True,
    )
    op.create_foreign_key(
        "fk_character_voice_id_character_voice",
        TABLE,
        "character_voice",
        ["voice_id"],
        ["id"],
        ondelete="RESTRICT",
    )
    op.create_index("ix_character_voice_id", TABLE, ["voice_id"], unique=False)


def downgrade() -> None:
    op.add_column(TABLE, sa.Column("voice_uuid", sa.Uuid(as_uuid=True), nullable=True))
    # ko 행의 UUID 만 되돌린다 — 060 시절 값이 그것이다. 다른 언어 행은 사라진다.
    op.execute(
        """
        UPDATE character AS c
        SET voice_uuid = l.voice_id
        FROM character_voice_language AS l
        WHERE l.character_voice_id = c.voice_id
          AND l.language = 'ko'
        """
    )
    op.drop_index("ix_character_voice_id", table_name=TABLE)
    op.drop_constraint("fk_character_voice_id_character_voice", TABLE, type_="foreignkey")
    op.drop_column(TABLE, "voice_id")
    op.alter_column(
        TABLE,
        "voice_uuid",
        new_column_name="voice_id",
        existing_type=sa.Uuid(as_uuid=True),
        existing_nullable=True,
    )
    op.drop_index(
        "ix_character_voice_language_character_voice_id",
        table_name="character_voice_language",
    )
    op.drop_table("character_voice_language")
    op.drop_table("character_voice")
