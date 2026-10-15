import copy
import json
import pytest
from pydantic import ValidationError
from sqlalchemy import select
from app.api.schemas.character import StageIntroPanel
from app.models.character.character import Character
from app.models.character.character_stage import CharacterStage
from app.models.character.character_stage_intro_panel import CharacterStageIntroPanel as Panel
from scripts.load_interactive_stage_stories import load_document, prepare_rows, replace_rows


def test_all_approved_stages_have_three_images_and_an_arrival():
    document = load_document()
    assert len(document['stages']) == 126
    for locale, count in (('ko', 30), ('hi', 24), ('en', 24), ('ja', 24), ('es', 24)):
        localized = [s for s in document['stages'] if s.get('locale', 'ko') == locale]
        assert len(localized) == count
        assert len({(s['character_handle'], s['stage_no']) for s in localized}) == count
    assert len({s['character_handle'] for s in document['stages']}) == 10
    for stage in document['stages']:
        photos = {p['image'] for p in stage['panels'] if p['type'] == 'PHOTO'}
        # 사진이 아직 없는 편은 photos_pending 으로 사진 패널 없이 글만 싣는다(2026-10-14 기준 없음).
        assert len(photos) == (0 if stage.get('photos_pending') else 3)
        assert sum(p['type'] == 'CHOICE' for p in stage['panels']) == 1
        assert stage['panels'][-1]['action_text']
        # 검은 화면 프롤로그는 첫 독백부터 이어진다(대개 1·2, 이하은 3단계는 1~4).
        prologue = stage['panels'][0]['presentation']['prologue_panel_nos']
        assert prologue == list(range(1, len(prologue) + 1)) and len(prologue) >= 2
    # 스페인어판 남규리(yoon-chaerin)만 아직 사진 없이 글만 싣는다(main 의 번역이 사진 이전 판 기준).
    pending = {(s['character_handle'], s.get('locale', 'ko')) for s in document['stages'] if s.get('photos_pending')}
    assert pending == {('yoon-chaerin', 'es')}


def test_pending_stage_cannot_smuggle_photos_and_locales_are_checked(tmp_path):
    stage = copy.deepcopy(load_document()['stages'][0])
    stage['photos_pending'] = True
    path = tmp_path / 'bundle.json'
    path.write_text(json.dumps({'stages': [stage]}))
    with pytest.raises(ValueError, match='photos_pending'):
        load_document(path)
    stage.pop('photos_pending')
    stage['locale'] = 'fr'
    path.write_text(json.dumps({'stages': [stage]}))
    with pytest.raises(ValueError, match='unsupported locale'):
        load_document(path)


@pytest.mark.parametrize('options', [[], [{'id':'same','text':'a','response':'b'}, {'id':'same','text':'c','response':'d'}]])
def test_malformed_choices_are_rejected(options):
    with pytest.raises(ValidationError):
        StageIntroPanel(no=1, type='CHOICE', text='pick', choices=options)


async def test_profile_roundtrips_choices_and_import_preserves_identity(client, db, add_call_stage_catalog):
    db.add(Character(id=2, name='이서연', handle='lee-seoyeon'))
    await db.flush()
    await add_call_stage_catalog(2)
    before = (await db.execute(select(CharacterStage.id, CharacterStage.stage_uid).where(CharacterStage.character_id == 2))).all()
    document = {'stages': [load_document()['stages'][0]]}
    prepared = await db.run_sync(lambda session: prepare_rows(session.connection(), document))
    await db.run_sync(lambda session: replace_rows(session.connection(), prepared))
    after = (await db.execute(select(CharacterStage.id, CharacterStage.stage_uid).where(CharacterStage.character_id == 2))).all()
    assert before == after
    response = await client.get('/api/v1/characters/2')
    assert response.status_code == 200
    panels = response.json()['stages'][0]['intro_panels']
    expected = dict(document['stages'][0]['panels'][0]['presentation'])
    if expected.get('layout') == 'photo_chat':
        from app.api.schemas.character import PHOTO_CHAT_DEFAULT_TIMING

        expected['timing'] = {**PHOTO_CHAT_DEFAULT_TIMING, **(expected.get('timing') or {})}
    assert panels[0]['presentation'] == expected
    assert [p['no'] for p in panels] == list(range(1, len(document['stages'][0]['panels']) + 1))
    choice = next(p for p in panels if p['type'] == 'CHOICE')
    assert len(choice['choices']) == 2
    assert choice['choices'][0]['response_type'] == 'MESSAGE'
    assert panels[-1]['type'] == 'ARRIVAL'
    assert panels[-1]['label'] == document['stages'][0]['panels'][-1]['label']
    await db.run_sync(lambda session: replace_rows(session.connection(), prepared))
    assert len((await db.scalars(select(Panel).where(Panel.character_stage_id == prepared[0]['stage_id']))).all()) == len(document['stages'][0]['panels'])


async def test_missing_target_preflight_preserves_existing_intro(db, add_call_stage_catalog):
    db.add(Character(id=2, name='이서연', handle='lee-seoyeon'))
    await db.flush()
    await add_call_stage_catalog(2)
    stage = await db.scalar(select(CharacterStage).where(CharacterStage.character_id == 2, CharacterStage.stage_no == 1))
    db.add(Panel(character_stage_id=stage.id, panel_no=1, panel_type='MONOLOGUE', text='기존 이야기'))
    await db.flush()
    document = {'stages': copy.deepcopy(load_document()['stages'][:2])}
    document['stages'][1]['character_handle'] = 'missing-character'
    with pytest.raises(ValueError, match='stage missing'):
        await db.run_sync(lambda session: prepare_rows(session.connection(), document))
    assert (await db.scalar(select(Panel).where(Panel.character_stage_id == stage.id))).text == '기존 이야기'

@pytest.mark.parametrize('field', ['id', 'text', 'response'])
def test_blank_choice_content_is_rejected(field):
    options = [{'id':'a','text':'first','response':'reply'}, {'id':'b','text':'second','response':'another'}]
    options[0][field] = '   '
    with pytest.raises(ValidationError):
        StageIntroPanel(no=1, type='CHOICE', text='pick', choices=options)


@pytest.mark.parametrize('locale, message', [('en', 'Hi, this is Seoyeon :)'), ('hi', 'नमस्ते, मैं सोयोन हूँ।')])
async def test_requested_locale_gets_its_own_panel_set_and_falls_back_to_korean(client, db, add_call_stage_catalog, locale, message):
    db.add(Character(id=2, name='이서연', handle='lee-seoyeon'))
    await db.flush()
    await add_call_stage_catalog(2)
    stages = load_document()['stages']
    english = copy.deepcopy(stages[0])
    english['locale'] = locale
    english['panels'][2]['text'] = message
    document = {'stages': [stages[0], stages[1], english]}
    prepared = await db.run_sync(lambda session: prepare_rows(session.connection(), document))
    await db.run_sync(lambda session: replace_rows(session.connection(), prepared))
    # 다시 돌려도 언어별 한 벌씩만 남는다.
    await db.run_sync(lambda session: replace_rows(session.connection(), prepared))

    korean = (await client.get('/api/v1/characters/2')).json()
    assert korean['content_locale'] == 'ko'
    assert korean['stages'][0]['intro_panels'][2]['text'] == stages[0]['panels'][2]['text']

    body = (await client.get('/api/v1/characters/2', params={'locale': locale})).json()
    assert body['content_locale'] == locale
    first, second = body['stages'][0]['intro_panels'], body['stages'][1]['intro_panels']
    assert [p['no'] for p in first] == list(range(1, len(stages[0]['panels']) + 1))
    assert first[2]['text'] == message
    # 번역이 없는 단계는 한국어 벌 그대로다.
    assert second[2]['text'] == stages[1]['panels'][2]['text']

    assert (await client.get('/api/v1/characters/2', params={'locale': 'fr'})).status_code == 422


async def test_deploy_path_skips_characters_this_environment_lacks(db, add_call_stage_catalog):
    db.add(Character(id=2, name='이서연', handle='lee-seoyeon'))
    await db.flush()
    await add_call_stage_catalog(2)
    document = {'stages': copy.deepcopy(load_document()['stages'][:2])}
    document['stages'][1]['character_handle'] = 'missing-character'
    prepared = await db.run_sync(lambda session: prepare_rows(session.connection(), document, skip_missing=True))
    assert len(prepared) == 1 and prepared[0]['locale'] == 'ko'


#: 만나기 전에 그녀가 사진을 채팅으로 보내 오는 편 — 사진 사이사이에 문자가 이어진다.
PHOTOS_SENT_IN_CHAT = {('lee-seoyeon', 1)}


def test_every_korean_stage_uses_photo_chat_in_story_order():
    """모든 스테이지가 photo_chat 이다: 대화(있으면) → 사진 → 장면 자막 → 도착.

    연락이 있는 편은 연락·선택이 첫 사진보다 앞에 오고, 만난 뒤에는 문자를 주고받지 않는다.
    연락처를 모르는 첫 만남 편은 연락 없이 바로 장면으로 간다.
    프로필 사진 훔쳐보기(PHOTO.profile)는 채팅방 안에서 열렸다 닫히므로 '첫 사진'으로 치지 않는다.
    """
    stages = [s for s in load_document()['stages'] if s.get('locale', 'ko') == 'ko']
    for stage in stages:
        panels = stage['panels']
        presentation = panels[0]['presentation']
        assert presentation.get('layout') == 'photo_chat', (stage['character_handle'], stage['stage_no'])
        types = [p['type'] for p in panels]
        assert types[-1] == 'ARRIVAL'
        types = ['PROFILE' if p['type'] == 'PHOTO' and p.get('profile') else p['type'] for p in panels]
        if 'PHOTO' in types and 'MESSAGE' in types and (stage['character_handle'], stage['stage_no']) not in PHOTOS_SENT_IN_CHAT:
            first_photo = types.index('PHOTO')
            assert 'MESSAGE' not in types[first_photo:], (stage['character_handle'], stage['stage_no'])


def test_presentation_rejects_unknown_layout_and_timing_keys():
    base = load_document()['stages'][0]['panels'][0]
    ok = copy.deepcopy(base)
    ok['presentation'].update(layout='photo_chat', ending_line='안녕하세요', timing={'typing_ms': 600})
    assert StageIntroPanel.model_validate(ok).presentation.timing == {'typing_ms': 600}
    for bad in ({'layout': 'carousel'}, {'timing': {'typo_ms': 1}}, {'timing': {'typing_ms': 99999}}, {'ending_line': ''}):
        panel = copy.deepcopy(base)
        panel['presentation'].update(bad)
        with pytest.raises(ValidationError):
            StageIntroPanel.model_validate(panel)


def test_photo_chat_gets_server_default_prologue_hold():
    """검은 화면 상황 설명이 다 써진 뒤 지우기까지의 대기는 서버 기본값으로 짧게 준다."""
    from app.api.schemas.character import PHOTO_CHAT_DEFAULT_TIMING

    base = load_document()['stages'][0]['panels'][0]
    panel = copy.deepcopy(base)
    panel['presentation'].update(layout='photo_chat', timing=None)
    dumped = StageIntroPanel.model_validate(panel).model_dump()['presentation']
    assert dumped['timing']['prologue_hold_ms'] == PHOTO_CHAT_DEFAULT_TIMING['prologue_hold_ms']

    panel['presentation'].update(timing={'prologue_hold_ms': 1500, 'typing_ms': 600})
    dumped = StageIntroPanel.model_validate(panel).model_dump()['presentation']
    assert dumped['timing'] == {'prologue_hold_ms': 1500, 'typing_ms': 600}

    panel['presentation'].pop('layout', None)
    panel['presentation'].pop('timing', None)
    assert 'timing' not in StageIntroPanel.model_validate(panel).model_dump()['presentation']


async def test_photo_chat_fields_reach_the_app(client, db, add_call_stage_catalog):
    db.add(Character(id=2, name='이서연', handle='lee-seoyeon'))
    await db.flush()
    await add_call_stage_catalog(2)
    stage = next(s for s in load_document()['stages'] if (s['character_handle'], s['stage_no']) == ('lee-seoyeon', 2))
    prepared = await db.run_sync(lambda session: prepare_rows(session.connection(), {'stages': [stage]}))
    await db.run_sync(lambda session: replace_rows(session.connection(), prepared))
    response = await client.get('/api/v1/characters/2')
    stage_two = next(s for s in response.json()['stages'] if s['intro_panels'] and s['intro_panels'][0].get('presentation', {}).get('layout'))
    presentation = stage_two['intro_panels'][0]['presentation']
    assert presentation['layout'] == 'photo_chat'
    assert presentation['ending_line'] == stage['panels'][0]['presentation']['ending_line']
