import json

import psycopg
import pytest

from tests.migrations.conftest import _downgrade, _rows, _upgrade

OLD = '139_register_jung_daon'
NEW = '143_stage_intro_panel_profile'


def test_photo_profile_is_photo_only_and_downgrade_keeps_authored_profiles(migration_db):
    _upgrade(OLD)
    with psycopg.connect(migration_db) as c:
        c.execute("INSERT INTO character(id,name,character_uid) VALUES (991,'profile migration',gen_random_uuid())")
        c.execute("INSERT INTO character_stage(id,character_id,stage_no,stage_uid,mode,entry_relationship_stage,title,goal,turn_limit) VALUES (991,991,1,gen_random_uuid(),'MISSION','STRANGER','Title','Goal',10)")
        c.execute("INSERT INTO character_stage_intro_panel(character_stage_id,panel_no,panel_type,image_url) VALUES (991,1,'PHOTO','https://cdn.example/a.png')")
    _upgrade(NEW)
    assert _rows(migration_db, 'SELECT profile FROM character_stage_intro_panel WHERE character_stage_id=991') == [{'profile': None}]
    profile = {'name': '인포 지우', 'status': '상담은 카톡 채널로 편하게 :)'}
    with psycopg.connect(migration_db) as c:
        c.execute("UPDATE character_stage_intro_panel SET profile=%s WHERE character_stage_id=991", (json.dumps(profile),))
    assert _rows(migration_db, 'SELECT profile FROM character_stage_intro_panel WHERE character_stage_id=991')[0]['profile'] == profile
    with psycopg.connect(migration_db) as c:
        with pytest.raises(psycopg.errors.CheckViolation):
            c.execute("INSERT INTO character_stage_intro_panel(character_stage_id,panel_no,panel_type,text,profile) VALUES (991,2,'MONOLOGUE','x',%s)", (json.dumps(profile),))
    with pytest.raises(RuntimeError, match='Remove stage intro photo profiles'):
        _downgrade(OLD)
    assert _rows(migration_db, 'SELECT version_num FROM alembic_version')[0]['version_num'] == NEW
    with psycopg.connect(migration_db) as c:
        c.execute("UPDATE character_stage_intro_panel SET profile=NULL")
    _downgrade(OLD)
    assert 'profile' not in _rows(migration_db, 'SELECT * FROM character_stage_intro_panel WHERE character_stage_id=991')[0]
