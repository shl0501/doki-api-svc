"""통화 진입 소개를 DB 로 옮긴다 — 장마다 문구와 사진.

`character_stage.story` 는 문단 하나였다. 지금 화면은 **네 장을 넘기며** 읽고
장마다 사진이 따로 붙으므로 한 칸으로는 담기지 않는다. 표를 새로 만들어
장 단위로 쪼갠다 — 문구만 고치는 일이 앱 배포를 기다리지 않게 하는 게 목적이다.

`opening_line` 은 캐릭터가 통화를 열며 던지는 고정 첫 마디다. chat-svc 가
지금은 5명 15단계 전부 같은 한 줄(`CHAPTER_OPENING_LINE`)을 쓰는데, 그 값을
단계마다 우리가 정해 세션 요청에 실어 보내려면 정본이 여기 있어야 한다.

기존 `story` 는 지우지 않는다. 이 표가 비어 있는 단계는 앱이 예전처럼 그 값으로
떨어진다.
"""

import json
import pathlib

import sqlalchemy as sa
from alembic import op

revision = "045_stage_intro"
down_revision = "044_voice_set_repair"
branch_labels = None
depends_on = None

SEED = pathlib.Path(__file__).with_name("045_stage_intro_seed.json")


def upgrade() -> None:
    op.create_table(
        "character_stage_intro",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column("character_id", sa.BigInteger(), nullable=False),
        sa.Column("stage_no", sa.SmallInteger(), nullable=False),
        #: 1..N. 넘기는 순서 그대로다.
        sa.Column("page_no", sa.SmallInteger(), nullable=False),
        sa.Column("title", sa.Text(), nullable=False),
        #: 제목 아래 한 줄. 없는 장이 더 많다.
        sa.Column("body", sa.Text(), nullable=True),
        #: 이 장에 깔 사진. 비면 앱이 단계 사진으로 떨어진다.
        sa.Column("image_url", sa.Text(), nullable=True),
        sa.ForeignKeyConstraint(["character_id"], ["character.id"], ondelete="CASCADE"),
        sa.UniqueConstraint("character_id", "stage_no", "page_no", name="uq_stage_intro_page"),
    )
    op.create_index(
        "ix_character_stage_intro_lookup", "character_stage_intro", ["character_id", "stage_no"]
    )
    op.add_column("character_stage", sa.Column("opening_line", sa.Text(), nullable=True))

    if not SEED.exists():
        return
    seed = json.loads(SEED.read_text(encoding="utf-8"))
    conn = op.get_bind()
    for key, entry in seed.items():
        handle, stage_no = key.rsplit(":", 1)
        cid = conn.scalar(
            sa.text('SELECT id FROM "character" WHERE handle = :h'), {"h": handle}
        )
        if cid is None:
            # 그 캐릭터가 이 DB 에 없으면 건너뛴다. 시드가 마이그레이션을 깨면 안 된다.
            continue
        conn.execute(
            sa.text(
                "UPDATE character_stage SET opening_line = :o"
                " WHERE character_id = :c AND stage_no = :s"
            ),
            {"o": entry["opening"], "c": cid, "s": int(stage_no)},
        )
        for i, page in enumerate(entry["pages"], start=1):
            conn.execute(
                sa.text(
                    "INSERT INTO character_stage_intro"
                    " (character_id, stage_no, page_no, title, body)"
                    " VALUES (:c, :s, :p, :t, :b)"
                    " ON CONFLICT (character_id, stage_no, page_no) DO UPDATE"
                    " SET title = EXCLUDED.title, body = EXCLUDED.body"
                ),
                {"c": cid, "s": int(stage_no), "p": i,
                 "t": page["title"], "b": page.get("body")},
            )


def downgrade() -> None:
    op.drop_column("character_stage", "opening_line")
    op.drop_index("ix_character_stage_intro_lookup", table_name="character_stage_intro")
    op.drop_table("character_stage_intro")
