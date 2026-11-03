"""신규 캐릭터 등록의 식별자·비활성·멱등·빈 DB 계약을 실제 PostgreSQL로 확인한다."""
from uuid import NAMESPACE_URL, uuid5

import psycopg
from sqlalchemy import create_engine

from app.config import get_settings
from scripts.load_interactive_stage_stories import load_document, prepare_rows, replace_rows
from scripts.load_stage_intro_panels import apply_profile_cards, load_profile_cards
from tests.migrations.conftest import _downgrade, _rows, _upgrade

BEFORE = '125_content_locale_hi'
REVISION = '126_register_han_jiwoo'
HANDLE = 'han-jiwoo'


def test_empty_database_leaves_seed_id_space_untouched(migration_db):
    _upgrade(REVISION)
    assert _rows(migration_db, 'SELECT id FROM character') == []


def test_registration_and_content_are_repeatable_without_overwriting_existing_rows(migration_db):
    _upgrade(BEFORE)
    with psycopg.connect(migration_db) as c:
        c.execute("INSERT INTO character(id,name,handle,character_uid) VALUES (990,'기존 캐릭터','existing-character',gen_random_uuid())")
        c.execute("INSERT INTO character_stage(id,character_id,stage_no,stage_uid,mode,entry_relationship_stage,title,goal,turn_limit) VALUES (990,990,1,gen_random_uuid(),'MISSION','STRANGER','기존 제목','기존 목표',10)")
    _upgrade(REVISION)
    row = _rows(migration_db, "SELECT id,character_uid,name,job,age,height,voice_id,is_active,call_enabled,chat_enabled FROM character WHERE handle='han-jiwoo'")[0]
    assert row['id'] > 990
    assert str(row['character_uid']) == str(uuid5(NAMESPACE_URL, 'https://dokilabs.com/characters/han-jiwoo'))
    assert (row['name'], row['job'], row['age'], row['height']) == ('한지우','헬스장 인포 알바','26','170cm')
    assert row['voice_id'] is None
    assert [row[k] for k in ('is_active','call_enabled','chat_enabled')] == [False,False,False]
    stages = _rows(migration_db, f"SELECT id,stage_no,stage_uid,mode,entry_relationship_stage,turn_limit FROM character_stage WHERE character_id={row['id']} ORDER BY stage_no")
    assert [s['stage_no'] for s in stages] == [1,2,3]
    assert [s['entry_relationship_stage'] for s in stages] == ['STRANGER','ACQUAINTANCE','FLIRTING']
    assert all(s['id']>990 and s['mode']=='MISSION' and s['turn_limit']==10 for s in stages)
    assert [str(s['stage_uid']) for s in stages] == [str(uuid5(NAMESPACE_URL,f'https://dokilabs.com/characters/{HANDLE}/stages/{i}')) for i in (1,2,3)]

    # 등록 뒤 운영자가 편집한 행은 재실행으로 덮지 않는다.
    with psycopg.connect(migration_db) as c:
        c.execute("UPDATE character SET tagline='운영에서 편집한 값' WHERE handle='han-jiwoo'")
    _downgrade(BEFORE)
    _upgrade(REVISION)
    assert _rows(migration_db, "SELECT id,tagline FROM character WHERE handle='han-jiwoo'") == [{'id':row['id'],'tagline':'운영에서 편집한 값'}]
    assert _rows(migration_db, f"SELECT id,stage_no,stage_uid,mode,entry_relationship_stage,turn_limit FROM character_stage WHERE character_id={row['id']} ORDER BY stage_no") == stages
    assert _rows(migration_db, 'SELECT name FROM character WHERE id=990') == [{'name':'기존 캐릭터'}]

    # 배포 잡은 head 까지 올린 뒤 묶음을 적재한다 — 로더는 최신 카드 칸(133 `tags`)을 쓴다.
    _upgrade('head')
    document = load_document()
    stories = [s for s in document['stages'] if s['character_handle']==HANDLE]
    cards = [c for c in load_profile_cards() if c['character_handle']==HANDLE]
    engine = create_engine(get_settings().database_url_sync)
    try:
        for _ in range(2):
            with engine.begin() as connection:
                prepared = prepare_rows(connection, {**document,'stages':stories})
                replace_rows(connection, prepared)
                assert apply_profile_cards(connection,cards)==len(cards)==6
    finally:
        engine.dispose()
    assert _rows(migration_db, f'SELECT count(*) n FROM character_profile_card WHERE character_id={row["id"]}')[0]['n']==6
    card = _rows(migration_db, f'SELECT mbti,tmi_items FROM character_profile_card WHERE character_id={row["id"]} AND locale=\'ko\'')[0]
    assert card['mbti']=='ENFJ'
    assert [i['reveal_stage'] for i in card['tmi_items']]==[0,1,2,3]
    panels = _rows(migration_db, f'SELECT s.stage_no,p.panel_no,p.panel_type,p.image_url,p.presentation FROM character_stage_intro_panel p JOIN character_stage s ON s.id=p.character_stage_id WHERE s.character_id={row["id"]} AND p.locale=\'ko\' ORDER BY s.stage_no,p.panel_no')
    # 기대값은 번들에서 읽는다 — 이야기를 다듬어도 테스트를 손으로 고치지 않게.
    korean=[s for s in stories if s.get('locale','ko')=='ko']
    assert {s.get('locale','ko') for s in stories}=={'ko','hi','en','ja','es','yue'}
    assert len(panels)==sum(len(s['panels']) for s in korean)
    for story in korean:
        selected=[p for p in panels if p['stage_no']==story['stage_no']]
        assert [p['panel_type'] for p in selected]==[p['type'] for p in story['panels']]
        assert [p['image_url'] for p in selected]==[p.get('image') for p in story['panels']]
        assert selected[0]['presentation']['prologue_panel_nos']==[1,2]
        assert selected[-1]['panel_type']=='ARRIVAL'
        assert sum(p['image_url'] is not None for p in selected)==3
    assert _rows(migration_db,"SELECT title,goal FROM character_stage WHERE id=990")==[{'title':'기존 제목','goal':'기존 목표'}]
