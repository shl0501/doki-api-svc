"""PHOTO 패널의 `profile`(그녀의 메신저 프로필 사진) — 스키마·묶음 검증·응답."""
import copy
import json

import pytest
from pydantic import ValidationError
from sqlalchemy import select

from app.api.schemas.character import StageIntroPanel
from app.models.character.character import Character
from app.models.character.character_stage_intro_panel import CharacterStageIntroPanel as Panel
from scripts.load_interactive_stage_stories import load_document, prepare_rows, replace_rows

PROFILE = {'name': '인포 지우', 'status': '상담은 카톡 채널로 편하게 :)'}


def _profiled_stage() -> dict:
    stage = copy.deepcopy(load_document()['stages'][0])
    photo = next(p for p in stage['panels'] if p['type'] == 'PHOTO')
    photo['profile'] = dict(PROFILE)
    return stage


def _write(tmp_path, stage) -> object:
    path = tmp_path / 'bundle.json'
    path.write_text(json.dumps({'stages': [stage]}, ensure_ascii=False))
    return path


def test_profile_serializes_on_photo_and_defaults_to_none():
    panel = StageIntroPanel(no=1, type='PHOTO', image='https://cdn.example/a.png', profile=PROFILE)
    assert panel.model_dump()['profile'] == PROFILE
    no_status = StageIntroPanel(no=1, type='PHOTO', image='https://cdn.example/a.png', profile={'name': '지우'})
    assert no_status.model_dump()['profile'] == {'name': '지우', 'status': None}
    assert StageIntroPanel(no=1, type='PHOTO', image='https://cdn.example/a.png').model_dump()['profile'] is None


@pytest.mark.parametrize('panel', [
    dict(no=1, type='MONOLOGUE', text='속마음', profile=PROFILE),
    dict(no=1, type='PHOTO', image='https://cdn.example/a.png', profile={'name': '   '}),
    dict(no=1, type='PHOTO', image='https://cdn.example/a.png', profile={'name': ''}),
    dict(no=1, type='PHOTO', image='https://cdn.example/a.png', profile={'status': '이름 없음'}),
    dict(no=1, type='PHOTO', image='https://cdn.example/a.png', profile={'name': 3}),
    dict(no=1, type='PHOTO', image='https://cdn.example/a.png', profile={'name': '지우', 'status': 5}),
])
def test_malformed_profile_is_rejected(panel):
    with pytest.raises(ValidationError):
        StageIntroPanel.model_validate(panel)


def test_loader_accepts_profile_photo_and_still_counts_it_as_one_of_three(tmp_path):
    stage = _profiled_stage()
    document = load_document(_write(tmp_path, stage))
    assert sum('profile' in p for p in document['stages'][0]['panels']) == 1
    # 프로필 사진도 세 장 중 하나다 — 하나를 빼면 여전히 거절한다.
    photo_nos = [p['no'] for p in stage['panels'] if p['type'] == 'PHOTO' and 'profile' not in p]
    stage['panels'] = [p for p in stage['panels'] if p['no'] != photo_nos[0]]
    for i, p in enumerate(stage['panels'], 1):
        p['no'] = i
    with pytest.raises(ValueError, match='exactly 3 different photos'):
        load_document(_write(tmp_path, stage))


@pytest.mark.parametrize('mutate', [
    lambda panels: next(p for p in panels if p['type'] == 'MONOLOGUE').update(profile=dict(PROFILE)),
    lambda panels: next(p for p in panels if 'profile' in p).update(profile={'name': ' '}),
    lambda panels: next(p for p in panels if 'profile' in p).update(profile={'name': '지우', 'status': ['x']}),
])
def test_loader_rejects_misplaced_or_malformed_profile(tmp_path, mutate):
    stage = _profiled_stage()
    mutate(stage['panels'])
    with pytest.raises(ValueError):
        load_document(_write(tmp_path, stage))


async def test_profile_is_stored_and_served_on_its_photo_panel(client, db, add_call_stage_catalog):
    db.add(Character(id=2, name='이서연', handle='lee-seoyeon'))
    await db.flush()
    await add_call_stage_catalog(2)
    stage = _profiled_stage()
    document = {'stages': [stage]}
    prepared = await db.run_sync(lambda session: prepare_rows(session.connection(), document))
    await db.run_sync(lambda session: replace_rows(session.connection(), prepared))
    profiled_no = next(p['no'] for p in stage['panels'] if 'profile' in p)
    stored = await db.scalar(select(Panel).where(Panel.character_stage_id == prepared[0]['stage_id'], Panel.panel_no == profiled_no))
    assert stored.profile == PROFILE

    panels = (await client.get('/api/v1/characters/2')).json()['stages'][0]['intro_panels']
    by_no = {p['no']: p for p in panels}
    assert by_no[profiled_no]['type'] == 'PHOTO'
    assert by_no[profiled_no]['profile'] == PROFILE
    assert all(p['profile'] is None for p in panels if p['no'] != profiled_no)
