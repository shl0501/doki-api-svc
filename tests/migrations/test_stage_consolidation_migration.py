from pathlib import Path
import json
import psycopg
import pytest
from sqlalchemy import create_engine, inspect, text
from tests.migrations.conftest import _upgrade, _rows

OLD = "061_chat_history_refs"
NEW = "062_stage_consolidation"
UID = "11111111-1111-4111-8111-111111111111"
FREE_UID = "22222222-2222-4222-8222-222222222222"

def seed_old(url):
    with psycopg.connect(url) as c:
        c.execute("INSERT INTO character(id,name,character_uid) VALUES (1,'test',gen_random_uuid())")
        c.execute("INSERT INTO character_chapter(id,character_id,number,chapter_uid,mode,entry_stage,title,goal,turn_limit) VALUES (1,1,1,%s,'CHAPTER','STRANGER','Dialogue title','Goal',10),(2,1,4,%s,'FREE_CHAT','DATING','Free title','Free',NULL)",(UID,FREE_UID))
        c.execute("INSERT INTO character_stage(id,character_id,stage_no,kind,label,story) VALUES (10,1,1,'relationship','Display label','Story')")
        c.execute("INSERT INTO media(id,media_type) VALUES (1,'video'),(2,'image')")
        c.execute("INSERT INTO character_clip(id,character_id,media_id,clip_key,stage,stage_id,generation,status) VALUES (1,1,1,'idle',4,10,'v1','live')")
        c.execute("INSERT INTO character_media(id,character_id,media_id,usage_type,stage) VALUES (1,1,2,'stage_photo',1)")
        c.execute("INSERT INTO character_stage_intro(id,character_id,stage_no,page_no,title) VALUES (1,1,1,1,'Page')")
        c.execute("INSERT INTO member(id,status) VALUES (1,'active')")
        c.execute("INSERT INTO member_character(id,character_id,member_id,stage) VALUES (1,1,1,3)")
        c.execute("INSERT INTO video_chatting(id,member_character_id,character_id,member_id,mission_stage) VALUES (1,1,1,1,3),(2,1,1,1,3)")
        c.execute("INSERT INTO chat_run_finalization(run_id,member_id,character_id,chapter_uid,settlement) VALUES ('run',1,1,%s,%s)",(FREE_UID,json.dumps({'chapter_uid':FREE_UID})))
        c.execute("INSERT INTO call_finalization_intent(call_id,run_id) VALUES (1,'run')")

def test_consolidation_preserves_identity_content_and_repairs_stale_fk(migration_db):
    _upgrade(OLD)
    seed_old(migration_db)
    _upgrade(NEW)
    stages=_rows(migration_db,"SELECT id,stage_uid,stage_no,display_name,title,intro_story,mode FROM character_stage ORDER BY stage_no")
    assert stages[0]['id']==10 and str(stages[0]['stage_uid'])==UID
    assert stages[0]['display_name']=='Display label' and stages[0]['title']=='Dialogue title'
    assert stages[0]['intro_story']=='Story'
    assert stages[1]['display_name'] is None and str(stages[1]['stage_uid'])==FREE_UID
    assert stages[1]['mode']=='FREE_CHAT'
    assert _rows(migration_db,'SELECT character_stage_id FROM character_clip')[0]['character_stage_id']==stages[1]['id']
    assert _rows(migration_db,'SELECT character_stage_id FROM character_media')[0]['character_stage_id']==10
    calls=_rows(migration_db,'SELECT character_stage_id,mission_stage FROM video_chatting ORDER BY id')
    assert calls==[{'character_stage_id':stages[1]['id'],'mission_stage':3},{'character_stage_id':None,'mission_stage':3}]
    assert _rows(migration_db,'SELECT settlement FROM chat_run_finalization')[0]['settlement']=={'stage_uid':FREE_UID}
    assert _rows(migration_db,'SELECT cleared_stage_count FROM member_character')[0]['cleared_stage_count']==3
    with psycopg.connect(migration_db) as c:
        with pytest.raises(psycopg.errors.CheckViolation):
            c.execute("UPDATE character_stage SET turn_limit=NULL WHERE id=10")

@pytest.mark.parametrize('corrupt_sql', [
    "UPDATE character_stage SET kind='bonus' WHERE id=10",
    "UPDATE character_clip SET stage=99 WHERE id=1",
])
def test_preflight_fails_before_schema_changes(migration_db,corrupt_sql):
    _upgrade(OLD);seed_old(migration_db)
    with psycopg.connect(migration_db) as c:c.execute(corrupt_sql)
    with pytest.raises(RuntimeError,match='preflight failed'):_upgrade(NEW)
    assert _rows(migration_db,'SELECT version_num FROM alembic_version')[0]['version_num']==OLD
    assert _rows(migration_db,"SELECT count(*) AS n FROM information_schema.columns WHERE table_name='character_stage' AND column_name='stage_uid'")[0]['n']==0

def test_fresh_schema_and_current_seed_roundtrip(migration_db):
    # 번들은 head 리비전(093, `character.voice_id` BIGINT FK + 음성 묶음 표)을 전제한다.
    _upgrade("head")
    import scripts.seed as seed
    from app.config import get_settings
    engine=create_engine(get_settings().database_url_sync)
    original=seed._engine
    seed._engine=lambda:engine
    try:
        path=Path(__file__).parents[2] / 'data/seed/content.json'
        assert seed.cmd_load(path,replace=False,dry_run=False,terms_dir=Path(__file__).parents[2] / "data/seed/terms")==0
        assert seed.cmd_load(path,replace=False,dry_run=False,terms_dir=Path(__file__).parents[2] / "data/seed/terms")==0
    finally:
        seed._engine=original
    assert _rows(migration_db,'SELECT count(*) AS n FROM character_stage')[0]['n']==38
    assert _rows(migration_db,'SELECT count(*) AS n FROM character_clip')[0]['n']==1593
    assert _rows(migration_db,'SELECT count(*) AS n FROM member_stage_settlement')[0]['n']==0
    # 통화가 열린 캐릭터마다 음성 묶음 하나와 ko 행 하나(ADR-0025). 공개 예정 캐릭터 넷은 아직 음성이 없다.
    assert _rows(migration_db,"SELECT count(*) AS n FROM character c JOIN character_voice v ON v.id=c.voice_id JOIN character_voice_language l ON l.character_voice_id=v.id AND l.language='ko'")[0]['n']==7


def test_migrated_schema_matches_runtime_metadata(migration_db):
    _upgrade("head")
    from app.config import get_settings
    from app.db.base import Base
    engine=create_engine(get_settings().database_url_sync)
    db=inspect(engine)
    for name in ("character_stage","character_clip","character_media","character_stage_intro_page","member_stage_settlement","member_character","chat_run_finalization","call_finalization_intent","video_chatting"):
        table=Base.metadata.tables[name]
        columns={c['name']:c for c in db.get_columns(name)}
        assert set(columns)==set(table.c.keys()),name
        for column in table.c:
            actual=columns[column.name]
            assert actual['nullable']==column.nullable,(name,column.name)
            expected=column.type._variant_mapping.get('postgresql', column.type).compile(dialect=engine.dialect)
            assert actual['type'].compile(dialect=engine.dialect)==expected,(name,column.name)
        assert {i.name for i in table.indexes}=={i['name'] for i in db.get_indexes(name) if not i.get('duplicates_constraint')},name
        expected_unique={tuple(c.columns.keys()) for c in table.constraints if c.__class__.__name__=='UniqueConstraint'}
        assert expected_unique=={tuple(c['column_names']) for c in db.get_unique_constraints(name)},name
        expected_fk={(tuple(c.column_keys),tuple(e.target_fullname for e in c.elements),c.ondelete) for c in table.foreign_key_constraints}
        actual_fk={(tuple(c['constrained_columns']),tuple(c['referred_table']+'.'+col for col in c['referred_columns']),c['options'].get('ondelete')) for c in db.get_foreign_keys(name)}
        assert expected_fk==actual_fk,name
