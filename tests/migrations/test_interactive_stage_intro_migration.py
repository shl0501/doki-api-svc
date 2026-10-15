import json
import psycopg
import pytest
from sqlalchemy import create_engine, inspect
from app.config import get_settings
from app.db.base import Base
from tests.migrations.conftest import _upgrade, _downgrade, _rows

OLD = '105_dev_video_parity'
NEW = '106_interactive_stage_intro'


def test_interactive_intro_preserves_legacy_and_guards_downgrade(migration_db):
    _upgrade(OLD)
    with psycopg.connect(migration_db) as c:
        c.execute("INSERT INTO character(id,name,character_uid) VALUES (990,'story migration',gen_random_uuid())")
        c.execute("INSERT INTO character_stage(id,character_id,stage_no,stage_uid,mode,entry_relationship_stage,title,goal,turn_limit) VALUES (990,990,1,gen_random_uuid(),'MISSION','STRANGER','Title','Goal',10)")
        c.execute("INSERT INTO character_stage_intro_panel(character_stage_id,panel_no,panel_type,text) VALUES (990,1,'MONOLOGUE','legacy story')")
    before = _rows(migration_db, 'SELECT id,stage_uid FROM character_stage WHERE id=990')
    _upgrade(NEW)
    assert _rows(migration_db, 'SELECT id,stage_uid FROM character_stage WHERE id=990') == before
    assert _rows(migration_db, 'SELECT text,choices,action_text FROM character_stage_intro_panel WHERE character_stage_id=990') == [{'text':'legacy story','choices':None,'action_text':None}]
    engine = create_engine(get_settings().database_url_sync)
    try:
        columns = {c['name']:c for c in inspect(engine).get_columns('character_stage_intro_panel')}
        expected = Base.metadata.tables['character_stage_intro_panel']
        # locale 은 다음 리비전(107)이, image_media_id 는 132 가, profile 은 140 이 더한다.
        later = {'locale', 'image_media_id', 'profile'}
        assert set(columns) == set(expected.c.keys()) - later
        for col in expected.c:
            if col.name in later:
                continue
            assert columns[col.name]['nullable'] == col.nullable
            col_type = col.type._variant_mapping.get('postgresql', col.type)
            assert columns[col.name]['type'].compile(dialect=engine.dialect) == col_type.compile(dialect=engine.dialect)
    finally:
        engine.dispose()
    choices = [{'id':'a','text':'hello','response':'hi'}, {'id':'b','text':'hey','response':'hey'}]
    with psycopg.connect(migration_db) as c:
        c.execute("INSERT INTO character_stage_intro_panel(character_stage_id,panel_no,panel_type,text,choices) VALUES (990,2,'CHOICE','Pick',%s)", (json.dumps(choices),))
        c.execute("INSERT INTO character_stage_intro_panel(character_stage_id,panel_no,panel_type,text,action_text) VALUES (990,3,'ARRIVAL','Arrive','Meet')")
    assert _rows(migration_db, 'SELECT choices FROM character_stage_intro_panel WHERE panel_no=2')[0]['choices'] == choices
    with psycopg.connect(migration_db) as c:
        with pytest.raises(psycopg.errors.CheckViolation):
            c.execute("INSERT INTO character_stage_intro_panel(character_stage_id,panel_no,panel_type,text) VALUES (990,4,'CHOICE','invalid')")
    with pytest.raises(RuntimeError, match='Restore the legacy intro content'):
        _downgrade(OLD)
    assert _rows(migration_db, 'SELECT version_num FROM alembic_version')[0]['version_num'] == NEW
    assert len(_rows(migration_db, 'SELECT id FROM character_stage_intro_panel WHERE character_stage_id=990')) == 3
    with psycopg.connect(migration_db) as c:
        c.execute("DELETE FROM character_stage_intro_panel WHERE character_stage_id=990 AND panel_no>1")
    _downgrade(OLD)
    assert _rows(migration_db, 'SELECT text FROM character_stage_intro_panel WHERE character_stage_id=990') == [{'text':'legacy story'}]
