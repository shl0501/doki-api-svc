"""계정 설정에서 새 chat-svc session까지의 언어 전달과 기존 run 보존."""

import json
from types import SimpleNamespace
from uuid import UUID

import httpx
import pytest
from fastapi import HTTPException

from app.config import Settings
from app.models.member.member import Member
from app.services.auth import create_access_token
from app.services.character import chat_svc
from app.services.character.chat_svc_http import ChatSvcRest

CHARACTER_UID = UUID('11111111-1111-4111-8111-111111111111')
CHAPTER_UID = '22222222-2222-4222-8222-222222222222'


@pytest.fixture
async def transport(monkeypatch, db_session_factory):
    async with db_session_factory() as db:
        db.add_all([Member(id=1, status='active'), Member(id=2, status='guest')])
        await db.commit()
    state = SimpleNamespace(active=None, posts=[], status=201, code='LOCALE_NOT_AVAILABLE')

    def handler(request):
        if request.method == 'GET':
            if request.url.path.endswith('/journey'):
                return httpx.Response(200, json={'chapters': [{'activeRunId': state.active}]})
            return httpx.Response(200, json={'chapter': {'status': 'ACTIVE'}, 'turn': {'remaining': 5}})
        state.posts.append(json.loads(request.content))
        if state.status == 409:
            return httpx.Response(409, json={'detail': {'error': {'code': state.code}}})
        return httpx.Response(201, json={'runId': f'run-{len(state.posts)}'})

    async def value(result):
        return result

    monkeypatch.setattr('app.db.session.AsyncSessionLocal', db_session_factory)
    monkeypatch.setattr(chat_svc, 'await_finalize', lambda *a: value(True))
    monkeypatch.setattr(chat_svc, '_register_run', lambda *a: value(True))
    monkeypatch.setattr(chat_svc, '_is_usable', lambda *a: value(True))
    monkeypatch.setattr(chat_svc, '_voice_id_for', lambda *a, **k: value(None))
    monkeypatch.setattr(chat_svc, '_display_name_for', lambda *a: value('Tester'))
    monkeypatch.setattr(
        chat_svc, '_next_chapter',
        lambda *a: value(chat_svc._NextStage(CHAPTER_UID, 'previous-pass')),
    )
    settings = Settings(_env_file=None, chat_svc_base_url='http://chat.test', chat_svc_internal_token='test-token')
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        monkeypatch.setattr(chat_svc, '_transport', ChatSvcRest(client, settings))
        yield state


def auth(member_id=1):
    return {'Authorization': f'Bearer {create_access_token(member_id)}'}


async def test_default_account_locale_is_forwarded_with_carryover(transport):
    assert await chat_svc.ensure_run(1, 1, CHARACTER_UID) == 'run-1'
    assert transport.posts == [{
        'locale': 'ko', 'voiceId': None, 'userDisplayName': 'Tester',
        'carryoverFromRunId': 'previous-pass',
    }]


@pytest.mark.parametrize('locale', ['en', 'ja'])
async def test_saved_preference_is_used_by_new_stream_run_and_is_account_scoped(
    transport, request_scoped_client, locale,
):
    response = await request_scoped_client.patch(
        '/api/v1/members/me/preferences', headers=auth(), json={'content_locale': locale},
    )
    assert response.status_code == 200
    assert await chat_svc.ensure_run_for_stream(1, 1, CHARACTER_UID) == 'run-1'
    assert transport.posts[-1]['locale'] == locale
    assert await chat_svc.ensure_run(2, 1, CHARACTER_UID) == 'run-2'
    assert transport.posts[-1]['locale'] == 'ko'


async def test_preference_change_preserves_active_run_and_applies_to_next_run(
    transport, request_scoped_client,
):
    assert await chat_svc.ensure_run(1, 1, CHARACTER_UID) == 'run-1'
    response = await request_scoped_client.patch(
        '/api/v1/members/me/preferences', headers=auth(), json={'content_locale': 'en'},
    )
    assert response.status_code == 200
    transport.active = 'run-1'
    assert await chat_svc.ensure_run(1, 1, CHARACTER_UID) == 'run-1'
    assert len(transport.posts) == 1
    transport.active = None
    assert await chat_svc.ensure_run(1, 1, CHARACTER_UID) == 'run-2'
    assert [p['locale'] for p in transport.posts] == ['ko', 'en']


async def test_active_run_reuse_does_not_read_new_account_preference(transport, monkeypatch):
    transport.active = 'pinned-run'

    async def unexpected(*args):
        raise AssertionError('active run must not read changed preferences')

    monkeypatch.setattr(chat_svc, '_content_locale_for', unexpected)
    assert await chat_svc.ensure_run(1, 1, CHARACTER_UID) == 'pinned-run'
    assert transport.posts == []


async def test_missing_member_does_not_create_a_default_language_run(transport):
    assert await chat_svc.ensure_run(999, 1, CHARACTER_UID) is None
    assert transport.posts == []


async def test_preference_database_failure_does_not_create_a_default_language_run(
    transport, monkeypatch,
):
    def broken_session():
        raise RuntimeError('test storage unavailable')

    monkeypatch.setattr('app.db.session.AsyncSessionLocal', broken_session)
    assert await chat_svc.ensure_run(1, 1, CHARACTER_UID) is None
    assert transport.posts == []


async def test_unavailable_locale_remains_409_without_a_korean_retry(
    transport, request_scoped_client,
):
    response = await request_scoped_client.patch(
        '/api/v1/members/me/preferences', headers=auth(), json={'content_locale': 'ja'},
    )
    assert response.status_code == 200
    transport.status = 409
    with pytest.raises(HTTPException) as error:
        await chat_svc.ensure_run(1, 1, CHARACTER_UID)
    assert error.value.status_code == 409
    assert error.value.detail == {'code': 'LOCALE_NOT_AVAILABLE', 'locale': 'ja'}
    assert len(transport.posts) == 1
    assert transport.posts[0]['locale'] == 'ja'


async def test_other_upstream_conflict_keeps_existing_failure_behavior(transport):
    transport.status = 409
    transport.code = 'ANOTHER_CONFLICT'
    assert await chat_svc.ensure_run(1, 1, CHARACTER_UID) is None
    assert len(transport.posts) == 1


async def test_call_creation_pins_locale_before_dispatch(db_session_factory, monkeypatch):
    from app.models import CallFinalizationIntent, Member
    from app.services.conversation import finalization_worker as worker
    from tests.services.test_call_session import unbound

    async with db_session_factory() as db:
        _, identity, call, request = await unbound(db)
        member = await db.get(Member, identity.member_id)
        member.content_locale = 'en'
        # 위임 통화는 그 언어의 Voice 가 있어야 세션 요청을 고정한다(ADR-0025).
        from uuid import uuid4
        from app.models import Character, CharacterVoice, CharacterVoiceLanguage
        bundle = CharacterVoice(name='b', languages=[CharacterVoiceLanguage(language='en', voice_id=uuid4())])
        db.add(bundle)
        await db.flush()
        (await db.get(Character, identity.character_id)).voice_id = bundle.id
        await db.commit()

    async def ready(*args, **kwargs):
        return True

    async def next_stage(*args, **kwargs):
        return chat_svc._NextStage(str(identity.stage_uid), None)

    async def dispatch(*args, **kwargs):
        async with db_session_factory() as db:
            intent = await db.get(CallFinalizationIntent, call.id)
            assert intent.session_request['body']['locale'] == 'en'
            member = await db.get(Member, identity.member_id)
            member.content_locale = 'ja'
            await db.commit()

    monkeypatch.setattr('app.db.session.AsyncSessionLocal', db_session_factory)
    monkeypatch.setattr(chat_svc, 'await_finalize', ready)
    monkeypatch.setattr(chat_svc, 'resolve_next_chapter', next_stage)
    monkeypatch.setattr(worker, 'dispatch_inline', dispatch)
    monkeypatch.setattr(chat_svc, '_rest', lambda: SimpleNamespace(configured=True))
    await chat_svc.ensure_run_for_call(identity.member_id, identity.character_id, request['character_uid'], call.id)
    async with db_session_factory() as db:
        intent = await db.get(CallFinalizationIntent, call.id)
        assert intent.session_request['body']['locale'] == 'en'


async def test_durable_call_locale_conflict_is_observable_409(db_session_factory, monkeypatch):
    from app.services.conversation import call_session, finalization_worker as worker
    from tests.services.test_call_session import unbound

    async with db_session_factory() as db:
        _, identity, call, request = await unbound(db)
        request['body']['locale'] = 'ja'
        await call_session.prepare_call_session_request(db, call_id=call.id, request=request)
        claim = await call_session.claim_due_call_session(db, now=worker.now(), lease_seconds=90)
        await db.commit()

    class Rest:
        session_path = staticmethod(ChatSvcRest.session_path)

        async def post(self, path, **kwargs):
            assert kwargs['json']['locale'] == 'ja'
            return httpx.Response(409, json={'detail': {'error': {'code': 'LOCALE_NOT_AVAILABLE'}}})

    monkeypatch.setattr(chat_svc, '_rest', lambda: Rest())
    await worker.process_call_session(db_session_factory, claim)
    with pytest.raises(HTTPException) as error:
        await worker.wait_for_call_session(db_session_factory, member_id=identity.member_id,
            character_id=identity.character_id, call_id=call.id, timeout_seconds=0.1)
    assert error.value.status_code == 409
    assert error.value.detail == {'code': 'LOCALE_NOT_AVAILABLE', 'locale': 'ja'}
