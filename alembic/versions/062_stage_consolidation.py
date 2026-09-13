"""Consolidate chapter identity and content into character_stage.

Revision ID: 062_stage_consolidation
Revises: 061_chat_history_refs

점검 중 일괄 전환. UUID와 기존 stage ID를 보존하고 숫자 stage로 025 FK를 재연결한다.
자동 downgrade 대신 점검 백업과 이전 애플리케이션을 함께 복원한다.
"""
from alembic import op
import sqlalchemy as sa
from scripts.stage_preflight import assert_transition

revision = "062_stage_consolidation"
down_revision = "061_chat_history_refs"
branch_labels = None
depends_on = None

def upgrade():
    bind = op.get_bind()
    assert_transition(bind)
    op.execute("SELECT setval(pg_get_serial_sequence('character_stage','id'), COALESCE((SELECT max(id) FROM character_stage),0)+1, false)")
    for column in (
        sa.Column("stage_uid", sa.Uuid(), nullable=True),
        sa.Column("mode", sa.String(20), nullable=True),
        sa.Column("entry_relationship_stage", sa.String(20), nullable=True),
        sa.Column("title", sa.String(200)), sa.Column("goal", sa.Text()),
        sa.Column("turn_limit", sa.SmallInteger()), sa.Column("stage_slug", sa.Text()),
        sa.Column("chat_content_revision", sa.String(200)),
        sa.Column("synced_at", sa.DateTime(timezone=True)),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    ):
        op.add_column("character_stage", column)
    op.execute("""INSERT INTO character_stage(character_id,stage_no,kind)
        SELECT c.character_id,c.number,CASE c.mode WHEN 'FREE_CHAT' THEN 'bonus' ELSE 'relationship' END
        FROM character_chapter c LEFT JOIN character_stage s ON s.character_id=c.character_id AND s.stage_no=c.number
        WHERE s.id IS NULL ORDER BY c.character_id,c.number""")
    op.execute("""UPDATE character_stage s SET stage_uid=c.chapter_uid,
        mode=CASE c.mode WHEN 'CHAPTER' THEN 'MISSION' ELSE c.mode END,
        entry_relationship_stage=c.entry_stage,title=c.title,goal=c.goal,turn_limit=c.turn_limit,
        stage_slug=c.chapter_slug,chat_content_revision=c.chat_chapter_revision,synced_at=c.synced_at
        FROM character_chapter c WHERE c.character_id=s.character_id AND c.number=s.stage_no""")
    for name in ("stage_uid", "mode", "entry_relationship_stage"):
        op.alter_column("character_stage", name, nullable=False)
    for old,new in (("label","display_name"),("look","appearance_note"),("story","intro_story")):
        op.alter_column("character_stage", old, new_column_name=new)
    op.drop_column("character_stage", "kind")
    op.create_unique_constraint("uq_character_stage_uid", "character_stage", ["stage_uid"])
    op.create_unique_constraint("uq_character_stage_character_id", "character_stage", ["character_id", "id"])
    for name, sql in {
        "no": "stage_no >= 1",
        "mode": "mode IN ('MISSION','FREE_CHAT')",
        "entry_relationship": "entry_relationship_stage IN ('STRANGER','ACQUAINTANCE','FLIRTING','DATING')",
        "turn_limit": "turn_limit IS NULL OR turn_limit >= 1",
        "mode_contract": "(mode = 'FREE_CHAT') = (turn_limit IS NULL)",
    }.items():
        op.create_check_constraint("ck_character_stage_" + name, "character_stage", sql)
    for table in ("character_clip", "character_media"):
        op.execute(f"UPDATE {table} x SET stage_id=s.id FROM character_stage s WHERE s.character_id=x.character_id AND s.stage_no=x.stage")
        op.alter_column(table, "stage_id", new_column_name="character_stage_id")
    op.alter_column("character_clip", "character_stage_id", nullable=False)
    # Drop constraints/indexes dependent on the duplicate character and stage columns.
    op.drop_constraint("uq_character_clip_key_generation", "character_clip", type_="unique")
    for name in ("ix_character_clip_character_id", "ix_character_clip_character_status", "ix_character_clip_character_stage"):
        if any(i["name"] == name for i in sa.inspect(bind).get_indexes("character_clip")):
            op.drop_index(name, table_name="character_clip")
    op.drop_column("character_clip", "character_id")
    op.drop_column("character_clip", "stage")
    op.create_unique_constraint("uq_character_clip_key_generation", "character_clip", ["character_stage_id","clip_key","generation"])
    op.drop_constraint("fk_character_media_stage", "character_media", type_="foreignkey")
    op.create_foreign_key("fk_character_media_stage_owner", "character_media", "character_stage", ["character_id","character_stage_id"], ["character_id","id"], ondelete="RESTRICT")
    op.drop_column("character_media", "stage")
    op.create_index("ix_character_media_character_stage_id", "character_media", ["character_stage_id"])
    op.create_check_constraint("ck_character_media_stage_scope", "character_media", "(usage_type IN ('stage_preview','stage_photo','stage_success','stage_fail')) = (character_stage_id IS NOT NULL)")
    op.rename_table("character_stage_intro", "character_stage_intro_page")
    op.add_column("character_stage_intro_page", sa.Column("character_stage_id", sa.BigInteger()))
    op.execute("UPDATE character_stage_intro_page p SET character_stage_id=s.id FROM character_stage s WHERE s.character_id=p.character_id AND s.stage_no=p.stage_no")
    op.alter_column("character_stage_intro_page", "character_stage_id", nullable=False)
    op.drop_constraint("uq_stage_intro_page", "character_stage_intro_page", type_="unique")
    op.drop_column("character_stage_intro_page", "character_id")
    op.drop_column("character_stage_intro_page", "stage_no")
    op.create_foreign_key("fk_stage_intro_page_stage", "character_stage_intro_page", "character_stage", ["character_stage_id"], ["id"], ondelete="RESTRICT")
    op.create_unique_constraint("uq_stage_intro_page", "character_stage_intro_page", ["character_stage_id","page_no"])
    op.add_column("video_chatting", sa.Column("character_stage_id", sa.BigInteger()))
    op.execute("""UPDATE video_chatting v SET character_stage_id=s.id
        FROM call_finalization_intent i JOIN chat_run_finalization r ON r.run_id=i.run_id
        JOIN character_stage s ON s.stage_uid=r.chapter_uid AND s.character_id=r.character_id
        WHERE i.call_id=v.id AND s.character_id=v.character_id""")
    op.create_foreign_key("fk_video_chatting_stage", "video_chatting", "character_stage", ["character_stage_id"], ["id"], ondelete="SET NULL")
    op.create_index("ix_video_chatting_character_stage_id", "video_chatting", ["character_stage_id"])
    op.alter_column("member_character", "stage", new_column_name="cleared_stage_count")
    op.alter_column("member_character", "stage_updated_at", new_column_name="progress_updated_at")
    op.rename_table("member_chapter_settlement", "member_stage_settlement")
    op.alter_column("member_stage_settlement", "chapter_uid", new_column_name="stage_uid")
    op.alter_column("chat_run_finalization", "chapter_uid", new_column_name="stage_uid")
    # Names are public to schema tooling even when PostgreSQL keeps them after a rename.
    for old,new in (("uq_member_chapter_settlement_run","uq_member_stage_settlement_run"),("ck_member_chapter_settlement_outcome","ck_member_stage_settlement_outcome")):
        op.execute(f'ALTER TABLE member_stage_settlement RENAME CONSTRAINT {old} TO {new}')
    for old,new in (("idx_member_chapter_settlement_pair","idx_member_stage_settlement_pair"),("ix_member_chapter_settlement_member_id","ix_member_stage_settlement_member_id")):
        op.execute(f'ALTER INDEX IF EXISTS {old} RENAME TO {new}')
    op.execute("""UPDATE chat_run_finalization
        SET settlement=(settlement - 'chapter_uid') || jsonb_build_object('stage_uid', settlement->'chapter_uid')
        WHERE settlement ? 'chapter_uid'""")
    for suffix in ("member_id", "character_id", "member_character_id"):
        op.execute(f"ALTER INDEX IF EXISTS ix_vedio_chatting_{suffix} RENAME TO ix_video_chatting_{suffix}")
    op.drop_table("character_chapter")

def downgrade():
    raise RuntimeError("061 has no automatic downgrade. Restore the maintenance database backup and previous application together.")
